"""Provenance metadata: embed author/copyright/watermark-ID as EXIF (JPEG) or
PNG text chunks when saving the final watermarked file, and read the ID back.
"""

from PIL import Image, PngImagePlugin

from .primitives import FLATTEN_BACKGROUND, drops_alpha, flatten_alpha, has_transparency

try:
    import piexif
except ImportError:
    piexif = None

# PNG text-chunk key and EXIF tag (Exif IFD "ImageUniqueID", 0xA420 - the tag
# EXIF defines for exactly this: a unique identifier for the image) that carry
# the watermark ID (wmcore.wmid). Like every metadata field, anyone can strip
# them; they are the cheapest layer and the first one platforms remove.
PNG_ID_KEY = "WatermarkID"


def icc_color_space(profile):
    """The data colour space an ICC profile describes - "RGB", "GRAY", "CMYK", "Lab", ... - read from the profile
    header (bytes 16-19), or None if `profile` is not long enough to have one."""
    if not profile or len(profile) < 20:
        return None
    return bytes(profile[16:20]).decode("latin-1").strip()


def _profile_fits(profile, image):
    """Whether `profile` can honestly describe the pixels of `image` as they are saved: an RGB profile on RGB(A)
    pixels, a gray one on L / LA. A CMYK profile on pixels that were converted to RGB, or a gray one on RGB, would make
    a colour-managed viewer misread them worse than having no profile at all."""
    space = icc_color_space(profile)
    if image.mode in ("RGB", "RGBA"):
        return space == "RGB"
    if image.mode in ("L", "LA"):
        return space == "GRAY"
    return False


def writes_wm_id(output_path):
    """Whether save_with_metadata() can put a watermark ID into a file at this
    path: PNG always; JPEG only with piexif installed; other formats (WebP,
    BMP, TIFF) don't get metadata from this function at all."""
    low = output_path.lower()
    if low.endswith(".png"):
        return True
    if low.endswith((".jpg", ".jpeg")):
        return piexif is not None
    return False


def save_with_metadata(image, output_path, author=None, copyright_text=None, jpeg_quality=95, notify=print,
                       wm_id=None, background=FLATTEN_BACKGROUND, icc_profile=None):
    """Write `image` to `output_path`, the format following the extension.

    `icc_profile` (bytes) is written into the file when the format can hold one (PNG, JPEG, WebP, TIFF; not BMP) and
    the profile fits the pixels (see _profile_fits); without it, `image.info["icc_profile"]` is used if the image still
    carries one. Pillow's JPEG and WebP writers only take the profile as an argument - an image that went through
    convert() or Image.fromarray() has lost it - and a Display P3 photo saved without its profile is shown as sRGB,
    visibly less saturated. A profile that does not fit is left out rather than written wrong.

    JPEG and BMP cannot keep transparency (see primitives.OPAQUE_ONLY_EXTS), so an image that has some is laid
    on `background` (white unless told otherwise) instead of having its alpha band silently dropped. The
    pipeline already does this before it stamps the picture, so the marks sit on the pixels that get saved; this
    is the safety net for any other caller, and does nothing to an opaque image.
    """
    is_jpeg = output_path.lower().endswith((".jpg", ".jpeg"))
    wants_metadata = bool(author or copyright_text or wm_id)
    if drops_alpha(output_path):
        image = flatten_alpha(image, background) if has_transparency(image) else image
    icc_profile = icc_profile or image.info.get("icc_profile")
    icc = {"icc_profile": icc_profile} if icc_profile and _profile_fits(icc_profile, image) else {}

    if is_jpeg:
        rgb = image.convert("RGB")
        exif_bytes = None
        if wants_metadata and piexif is not None:
            exif_dict = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}
            if author:
                exif_dict["0th"][piexif.ImageIFD.Artist] = author.encode("utf-8")
            if copyright_text:
                exif_dict["0th"][piexif.ImageIFD.Copyright] = copyright_text.encode("utf-8")
            if wm_id:
                exif_dict["Exif"][piexif.ExifIFD.ImageUniqueID] = wm_id.encode("ascii")
            exif_bytes = piexif.dump(exif_dict)
        elif wants_metadata and piexif is None:
            notify("Note: install piexif (pip install piexif) to embed EXIF author/copyright/ID in JPEGs.")
        if exif_bytes:
            rgb.save(output_path, quality=jpeg_quality, exif=exif_bytes, **icc)
        else:
            rgb.save(output_path, quality=jpeg_quality, **icc)
    else:
        pnginfo = None
        if wants_metadata:
            pnginfo = PngImagePlugin.PngInfo()
            if author:
                pnginfo.add_text("Author", author)
            if copyright_text:
                pnginfo.add_text("Copyright", copyright_text)
            if wm_id:
                pnginfo.add_text(PNG_ID_KEY, wm_id)
        if pnginfo:
            image.save(output_path, pnginfo=pnginfo, **icc)
        else:
            image.save(output_path, **icc)


def read_wm_id_field(path):
    """The raw watermark-ID string stored in `path`'s metadata (PNG text chunk
    or JPEG EXIF ImageUniqueID), or None. Not validated - see wmcore.wmid.parse."""
    try:
        with Image.open(path) as img:
            fmt = img.format
            if fmt == "PNG":
                value = img.info.get(PNG_ID_KEY)
                return value if isinstance(value, str) else None
            if fmt == "JPEG" and piexif is not None:
                exif = img.info.get("exif")
                if not exif:
                    return None
                raw = piexif.load(exif).get("Exif", {}).get(piexif.ExifIFD.ImageUniqueID)
                return raw.decode("ascii", "replace") if raw else None
    except Exception:
        return None
    return None
