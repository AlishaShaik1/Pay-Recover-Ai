from dataclasses import dataclass
from io import BytesIO
import json
import subprocess
import sys
import shutil

from PIL import Image, ImageOps
import pymupdf

PDF = "application/pdf"
FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
MAX_ANALYSIS_PAGES = 8

class OCRUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class Word:
    left: float
    top: float
    right: float
    bottom: float
    text: str

    @property
    def center_y(self):
        return (self.top + self.bottom) / 2

    @property
    def height(self):
        return self.bottom - self.top


def layout_text(words):
    """Read rows top to bottom, retaining table column breaks through horizontal gaps."""
    rows: list[list[Word]] = []
    for word in sorted(words, key=lambda word: word.center_y):
        anchor = rows[-1][0] if rows else None
        if anchor and abs(anchor.center_y - word.center_y) <= max(2, min(anchor.height, word.height) * 0.55):
            rows[-1].append(word)
        else:
            rows.append([word])

    lines = []
    for row in rows:
        parts = []
        previous = None
        for word in sorted(row, key=lambda word: word.left):
            if previous:
                gap = word.left - previous.right
                parts.append("\t" if gap > max(previous.height, word.height) else " ")
            parts.append(word.text)
            previous = word
        lines.append("".join(parts))
    return "\n".join(lines)


def recognize_words(image):
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import Buffer
    except ImportError as error:
        raise OCRUnavailable("Local OCR requires Windows and the PayRecover OCR dependencies.") from error

    language = Language("en-US")
    engine = OcrEngine.try_create_from_language(language) or OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise OCRUnavailable("No Windows OCR language is installed. Install an OCR language in Windows settings.")

    dimension = min(3500, OcrEngine.max_image_dimension)
    image.thumbnail((dimension, dimension), Image.Resampling.LANCZOS)
    # Small web previews can have text below the size Windows OCR reads reliably.
    scale = min(2, dimension / max(image.size), 2000 / max(image.size))
    if scale > 1:
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    with image.convert("RGBA") as rgba, Image.new("RGBA", image.size, "white") as background:
        background.alpha_composite(rgba)
        pixels = background.tobytes("raw", "BGRA")
    buffer = Buffer(len(pixels))
    buffer.length = len(pixels)
    memoryview(buffer)[:] = pixels
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        buffer, BitmapPixelFormat.BGRA8, image.width, image.height,
    )
    try:
        result = engine.recognize_async(bitmap).get()
        words = []
        for line in result.lines:
            for word in line.words:
                rect = word.bounding_rect
                words.append(Word(rect.x, rect.y, rect.x + rect.width, rect.y + rect.height, word.text))
        return words
    finally:
        bitmap.close()


def _recognize_in_child(image):
    try:
        from winrt.runtime import ApartmentType, init_apartment, uninit_apartment
    except ImportError as error:
        raise OCRUnavailable("Local OCR requires Windows and the PayRecover OCR dependencies.") from error
    try:
        init_apartment(ApartmentType.MULTI_THREADED)
        try:
            return layout_text(recognize_words(image))
        finally:
            uninit_apartment()
    except OCRUnavailable:
        raise
    except (RuntimeError, OSError) as error:
        raise OCRUnavailable("Windows OCR could not read the image. Retry analysis or review the draft manually.") from error


def recognize_image(image):
    if sys.platform != "win32":
        executable = shutil.which("tesseract")
        if not executable:
            raise OCRUnavailable("Install Tesseract and its English language data on the server to read scans.")
        with image.copy() as prepared, BytesIO() as scan:
            prepared.thumbnail((3500, 3500), Image.Resampling.LANCZOS)
            prepared.convert("RGB").save(scan, format="PNG")
            try:
                result = subprocess.run(
                    [executable, "stdin", "stdout", "-l", "eng", "--psm", "3"],
                    input=scan.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30,
                )
            except (subprocess.TimeoutExpired, OSError) as error:
                raise OCRUnavailable("Server OCR could not finish. Retry or review the document manually.") from error
        if result.returncode:
            raise OCRUnavailable("Server OCR failed. Check Tesseract and its English language data.")
        return result.stdout.decode("utf-8", errors="replace").strip()
    # A native access violation cannot be caught reliably inside the invoice worker.
    with image.copy() as prepared, BytesIO() as scan:
        prepared.thumbnail((3500, 3500), Image.Resampling.LANCZOS)
        with prepared.convert("RGBA") as rgba:
            rgba.save(scan, format="PNG", compress_level=1)
        try:
            result = subprocess.run(
                [sys.executable, "-m", __name__],
                input=scan.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as error:
            raise OCRUnavailable("Windows OCR timed out. Retry analysis or review the draft manually.") from error
        except OSError as error:
            raise OCRUnavailable("The local OCR process could not start. Retry analysis or review the draft manually.") from error
    if result.returncode:
        raise OCRUnavailable("Windows OCR stopped while reading this scan. Retry analysis or review the draft manually.")
    try:
        output = json.loads(result.stdout)
    except ValueError as error:
        raise OCRUnavailable("Windows OCR returned an unreadable result. Retry analysis or review the draft manually.") from error
    if "error" in output:
        raise OCRUnavailable(output["error"])
    return output["text"]


def _ocr_main():
    with Image.open(BytesIO(sys.stdin.buffer.read())) as image:
        try:
            output = {"text": _recognize_in_child(image)}
        except OCRUnavailable as error:
            output = {"error": str(error)}
    print(json.dumps(output))


def extract_pages(contents, media_type, *, run_ocr):
    if media_type != PDF:
        with Image.open(BytesIO(contents)) as image:
            if image.format != FORMATS[media_type] or getattr(image, "n_frames", 1) != 1:
                raise ValueError("File does not match its declared single-image format")
            if image.width * image.height > 25_000_000:
                raise ValueError("Image exceeds 25 megapixels")
            image.load()
            if not run_ocr:
                return [""]
            with ImageOps.exif_transpose(image) as oriented:
                return [recognize_image(oriented)]

    with pymupdf.open(stream=contents, filetype="pdf") as pdf:
        if not pdf.is_pdf or pdf.needs_pass or not 1 <= len(pdf) <= 20:
            raise ValueError("Use an unlocked PDF of 1–20 pages")
        pages = []
        for page in pdf:
            words = [Word(*item[:5]) for item in page.get_text("words")]
            text = layout_text(words)
            if run_ocr and len(pdf) <= MAX_ANALYSIS_PAGES and len(words) < 8 and page.get_image_info():
                scale = min(3.2, 3500 / max(page.rect.width, page.rect.height))
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False)
                with Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples) as image:
                    text = recognize_image(image) or text
            pages.append(text)
        return pages


if __name__ == "__main__":
    _ocr_main()
