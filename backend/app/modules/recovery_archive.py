"""Archive the allowlisted public source register. Never fetch a tenant-supplied URL."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urldefrag, urlparse
from urllib.request import Request, urlopen

import pymupdf

ROOT = Path(__file__).with_name("legal_archive")
HOSTS = {"www.indiacode.nic.in", "www.msme.gov.in", "msmedi-chennai.gov.in", "api.sci.gov.in", "odr.msme.gov.in", "www.rbi.org.in"}
HOSTS.update({"ramp.msme.gov.in", "www.dcmsme.gov.in", "upload.indiacode.nic.in"})
HOSTS.add("cdnbbsr.s3waas.gov.in")
MIRRORS = {
    "https://odr.msme.gov.in/assets/pdf/MSE_Scheme_on_ODR_for_Delayed_Payment_Guidelines.pdf":
        "https://ramp.msme.gov.in/ramp/sites/default/files/2026-07/MSE_Scheme_on_ODR_for_Delayed_Payment_Guidelines.pdf",
    "https://www.indiacode.nic.in/bitstream/123456789/19412/1/msme_act_2006.pdf":
        "https://cdnbbsr.s3waas.gov.in/s3fd5a3f16c2001a93d9d64a1ec1d6196e/uploads/2026/09/202609291969132683.pdf",
    "https://www.rbi.org.in/scripts/notificationuser.aspx/upload/notification/docs/NotificationUser.aspx?Id=11060":
        "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=11060",
}


class SourceHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ignored = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.ignored += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.ignored = max(0, self.ignored - 1)

    def handle_data(self, data):
        if not self.ignored and data.strip():
            self.parts.append(data.strip())


def source_pages(contents, *, allow_ocr=False):
    if contents.startswith(b"%PDF-"):
        with pymupdf.open(stream=contents, filetype="pdf") as pdf:
            pages = [page.get_text() for page in pdf]
            if allow_ocr and not any(text.strip() for text in pages):
                from PIL import Image
                from app.modules.receivables.document_text import recognize_image
                if len(pdf) > 30:
                    raise ValueError("Scanned official source requires manual extraction")
                for index, page in enumerate(pdf):
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), colorspace=pymupdf.csRGB)
                    with Image.frombytes("RGB", (pix.width, pix.height), pix.samples) as image:
                        pages[index] = recognize_image(image)
        return pages
    parser = SourceHTML()
    parser.feed(contents.decode("utf-8", errors="replace"))
    text = "\n".join(parser.parts)
    if "Micro" not in text or "Delayed" not in text or len(text) < 4000:
        raise ValueError("Source returned a block/error page instead of official guidance")
    return [text]


def archive():
    from app.modules.recovery_legal import manifest
    ROOT.mkdir(exist_ok=True)
    manifest_path = ROOT / "manifest.json"
    previous = {row["url"]: row for row in json.loads(manifest_path.read_text(encoding="utf-8"))} if manifest_path.exists() else {}
    entries = []
    for url in sorted({urldefrag(row["url"])[0] for row in manifest().values()}):
        if previous.get(url, {}).get("status") == "archived":
            entries.append(previous[url])
            continue
        key = sha256(url.encode()).hexdigest()[:16]
        entry = {"url": url, "id": key, "retrieved_at": datetime.now(timezone.utc).isoformat()}
        try:
            download_url = MIRRORS.get(url, url)
            if urlparse(url).hostname not in HOSTS or not url.startswith("https://"):
                raise ValueError("Unapproved source host")
            with urlopen(Request(download_url, headers={"User-Agent": "PayRecover/0.1 public-source-archive"}), timeout=30) as response:
                if urlparse(response.url).hostname not in HOSTS:
                    raise ValueError("Source redirected outside approved hosts")
                contents = response.read(15_000_001)
            if len(contents) > 15_000_000:
                raise ValueError("Source exceeds archive size limit")
            is_pdf = contents.startswith(b"%PDF-")
            pages = source_pages(contents, allow_ocr=True)
            if not any(text.strip() for text in pages):
                raise ValueError("Source has no searchable text")
            digest = sha256(contents).hexdigest()
            entry.update(status="archived", sha256=digest, filename=digest + (".pdf" if is_pdf else ".html"),
                         media_type="application/pdf" if is_pdf else "text/html", pages=pages, fetched_url=download_url,
                         text_sha256=sha256(json.dumps(pages, ensure_ascii=False).encode()).hexdigest())
            (ROOT / entry["filename"]).write_bytes(contents)
        except Exception as error:
            entry.update(status="unavailable", error=str(error)[:200])
        entries.append(entry)
        print(f"{entry['status']}: {url}")
    (ROOT / "manifest.json").write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")


def entries():
    path = ROOT / "manifest.json"
    if not path.exists():
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))
    for row in rows:
        if row["status"] == "archived":
            contents = (ROOT / row["filename"]).read_bytes()
            if sha256(contents).hexdigest() != row["sha256"]:
                raise ValueError("Archived legal source checksum failed")
            pages = source_pages(contents)
            if any(text.strip() for text in pages):
                row["pages"] = pages
            elif sha256(json.dumps(row["pages"], ensure_ascii=False).encode()).hexdigest() != row.get("text_sha256"):
                raise ValueError("Archived OCR text checksum failed")
    return rows


def chunks():
    from app.modules.recovery_legal import manifest
    output = []
    for archived in entries():
        if archived["status"] != "archived":
            continue
        sources = [row for row in manifest().values() if urldefrag(row["url"])[0] == archived["url"]]
        source = sources[0]
        for page, text in enumerate(archived["pages"], 1):
            # Both Gazette URLs serve the same combined PDF: 2025 amendment on pages 1–2,
            # followed by the 2020 notification. Do not assign a 2025 effective date to older text.
            if source["id"] == "classification" and page > 2:
                continue
            if source["id"] == "udyam" and page < 3:
                continue
            version = {"act-s2": "Act 27 of 2006", "odr": "Published ODR scheme guidelines",
                       "rbi": "RBI master direction", "registration-timing": "Judgment · 10 January 2025"}.get(source["id"], source["version"])
            # Overlapping, page-anchored public chunks; no private case material enters this index.
            for part, start in enumerate(range(0, len(text), 1600)):
                passage = text[start:start + 1800].strip()
                if not passage:
                    continue
                output.append({"id": f"pub-{archived['id']}-{page}-{part}", "title": source["title"],
                               "version": version + f" · source page {page}",
                               "effective_from": source["effective_from"], "url": archived.get("fetched_url", archived["url"]) + f"#page={page}",
                               "summary": passage, "sha256": sha256(passage.encode()).hexdigest(),
                               "source_sha256": archived["sha256"], "archive_id": archived["id"],
                               "retrieved_at": archived["retrieved_at"], "hash_scope": "archived source passage",
                               "review_note": "Source snapshot; confirm amendments and applicability before legal reliance."})
    return output


if __name__ == "__main__":
    archive()
