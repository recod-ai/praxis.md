"""Reading a PDF: what the PDF says (app/bib.py's extract_hints), the
reference in Google Scholar's style, and the PDF's reading note (main.py's
reading routes). The network lookup is replaced by a canned record — these
tests never call the public APIs. Run with:
    uv run --with pytest pytest
"""

from fastapi.testclient import TestClient

from app import bib, config, main


def _pdf(lines: list[tuple[int, str]]) -> bytes:
    """A one-page PDF with one line of Helvetica per (size, text), top down."""
    y, ops = 760, []
    for size, text in lines:
        ops.append(f"BT /F1 {size} Tf 72 {y} Td ({text}) Tj ET")
        y -= size + 14
    stream = "\n".join(ops).encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return out


PAPER = _pdf([
    (30, "arXiv:1706.03762v7  [cs.CL]"),  # arXiv's stamp, bigger than the title
    (24, "Attention Is All You Need"),
    (10, "Ashish Vaswani, Noam Shazeer"),
])

RECORD = {
    "type": "inproceedings",
    "title": "Attention Is All You Need",
    "authors": [{"given": "Ashish", "family": "Vaswani"}, {"given": "Noam", "family": "Shazeer"}],
    "venue": "Neural Information Processing Systems",
    "pages": "5998-6008",
    "year": 2017,
    "arxiv": "1706.03762",
    "source": "Semantic Scholar",
}


def test_hints_skip_the_arxiv_stamp(tmp_path):
    path = tmp_path / "paper.pdf"
    path.write_bytes(PAPER)
    hints = bib.extract_hints(path)
    assert hints["arxiv"] == "1706.03762"
    assert hints["title"] == "Attention Is All You Need"


def test_scholar_bibtex():
    assert bib.format_bibtex(RECORD) == (
        "@inproceedings{vaswani2017attention,\n"
        "  title={Attention is all you need},\n"
        "  author={Vaswani, Ashish and Shazeer, Noam},\n"
        "  booktitle={Advances in neural information processing systems},\n"
        "  volume={30},\n"
        "  pages={5998--6008},\n"
        "  year={2017}\n"
        "}"
    )
    preprint = {**RECORD, "type": "preprint"}
    assert "journal={arXiv preprint arXiv:1706.03762}" in bib.format_bibtex(preprint)


def test_sentence_case_keeps_acronyms():
    assert bib.sentence_case("BERT: Pre-training of Deep Bidirectional Transformers") == "BERT: pre-training of deep bidirectional transformers"
    assert bib.sentence_case("ImageNet Classification with Deep CNNs") == "ImageNet classification with deep CNNs"
    assert bib.scholar_key({"title": "On the Difficulty of Training", "year": 2013, "authors": [{"given": "R", "family": "Pascanu"}]}) == "pascanu2013difficulty"


def test_citation_is_scholars_apa():
    c = bib.citation(bib.parse_bibtex(bib.format_bibtex(RECORD)))
    assert c["before"] + c["venue"] + c["after"] == (
        "Vaswani, A., & Shazeer, N. (2017). Attention is all you need. "
        "In Advances in neural information processing systems (pp. 5998-6008)."
    )


def _project_with_pdf(client, name="Reading lab", filename="attention.pdf", content=PAPER):
    client.post("/api/login", json={"username": "lia"})
    slug = client.post("/api/projects", json={"name": name}).json()["slug"]
    client.post(f"/api/projects/{slug}/folders", json={"path": "papers"})
    up = client.post(f"/api/projects/{slug}/attachments", data={"folder": "papers"}, files={"file": (filename, content)})
    assert up.status_code == 200, up.text
    return slug, f"/api/projects/{slug}/attachments/{up.json()['filename']}/reading?folder=papers"


def test_lookup_creates_the_reading_note_with_the_reference(monkeypatch):
    seen = {}
    monkeypatch.setattr(bib, "lookup", lambda hints, query=None: seen.update(hints=hints, query=query) or RECORD)
    client = TestClient(main.app)
    with client:
        slug, url = _project_with_pdf(client)
        view = client.get(url).json()
        assert view["note_id"] is None and view["record"] is None
        assert view["hints"]["arxiv"] == "1706.03762"

        view = client.post(url.replace("/reading?", "/reading/lookup?"), json={"query": None}).json()
        assert seen["hints"]["arxiv"] == "1706.03762"
        assert view["bib_source"] == "Semantic Scholar"
        assert view["bibtex"].startswith("@inproceedings{vaswani2017attention,")
        assert view["citation"]["venue"] == "Advances in neural information processing systems"

        note = client.get(f"/api/projects/{slug}/items/{view['note_id']}").json()
        assert note["metadata"]["pdf"] == "attention.pdf"
        assert note["body"].startswith("# Attention is all you need\n")
        assert "## Key contributions" in note["body"]  # templates/knowledge/reading.md
        # the BibTeX is written as a readable block in the note's file
        path = next(config.project_dir(slug).rglob(f"{view['note_id']}.md"))
        assert "bibtex: |" in path.read_text()

        # a second lookup updates the same note, never a second one
        client.post(url.replace("/reading?", "/reading/lookup?"), json={"query": "1706.03762"})
        notes = [i for i in client.get(f"/api/projects/{slug}/items").json() if i.get("pdf") == "attention.pdf"]
        assert len(notes) == 1 and seen["query"] == "1706.03762"


def test_no_match_is_a_404(monkeypatch):
    monkeypatch.setattr(bib, "lookup", lambda hints, query=None: None)
    client = TestClient(main.app)
    with client:
        _, url = _project_with_pdf(client, name="Unlucky lab")
        res = client.post(url.replace("/reading?", "/reading/lookup?"), json={})
        assert res.status_code == 404
        assert client.get(url).json()["note_id"] is None  # nothing created for a failed lookup


def test_reference_can_be_typed_and_cleared():
    client = TestClient(main.app)
    with client:
        _, url = _project_with_pdf(client, name="Manual lab")
        bibtex_url = url.replace("/reading?", "/reading/bibtex?")
        assert client.put(bibtex_url, json={"bibtex": "not bibtex"}).status_code == 400
        typed = "@article{doe2020thing,\n  title={A thing},\n  author={Doe, Jane},\n  journal={Nature},\n  year={2020}\n}"
        view = client.put(bibtex_url, json={"bibtex": typed}).json()
        assert view["bibtex"] == typed and view["bib_source"] == "manual"
        assert view["record"]["authors"] == [{"given": "Jane", "family": "Doe"}]
        view = client.put(bibtex_url, json={"bibtex": ""}).json()
        assert view["bibtex"] == "" and view["note_id"]  # the note (and its fichamento) stays


def test_start_reading_without_a_reference_and_only_for_pdfs():
    client = TestClient(main.app)
    with client:
        slug, url = _project_with_pdf(client, name="Notes lab")
        view = client.post(url).json()
        assert view["note_id"] and view["bibtex"] == ""
        assert client.post(url).json()["note_id"] == view["note_id"]  # idempotent

        png = b"\x89PNG\r\n\x1a\n" + b"0" * 16
        up = client.post(f"/api/projects/{slug}/attachments", data={"folder": "papers"}, files={"file": ("plot.png", png)})
        res = client.get(f"/api/projects/{slug}/attachments/{up.json()['filename']}/reading?folder=papers")
        assert res.status_code == 400


def test_reference_fields_are_written_as_typed():
    client = TestClient(main.app)
    with client:
        _, url = _project_with_pdf(client, name="Fields lab")
        fields_url = url.replace("/reading?", "/reading/reference?")
        assert client.put(fields_url, json={"title": " "}).status_code == 400
        view = client.put(fields_url, json={
            "type": "article", "title": "Attention Is All You Need",
            "authors": [{"family": "Vaswani", "given": "Ashish"}, {"family": "", "given": "nobody"}],
            "venue": "Nature Machine Intelligence", "volume": "3", "number": "4", "pages": "1-10",
            "year": "2018", "doi": "10.1000/xyz",
        }).json()
        assert view["bibtex"] == (
            "@article{vaswani2018attention,\n"
            "  title={Attention Is All You Need},\n"
            "  author={Vaswani, Ashish},\n"
            "  journal={Nature Machine Intelligence},\n"
            "  volume={3},\n"
            "  number={4},\n"
            "  pages={1--10},\n"
            "  year={2018},\n"
            "  doi={10.1000/xyz}\n"
            "}"
        )
        assert view["bib_source"] == "manual" and view["record"]["doi"] == "10.1000/xyz"
        # the citation keeps the case it was typed in
        c = view["citation"]
        assert c["before"] + c["venue"] + c["after"] == "Vaswani, A. (2018). Attention Is All You Need. Nature Machine Intelligence, 3(4), 1-10."


def test_rename_carries_the_reading_note_and_embeds_along():
    client = TestClient(main.app)
    with client:
        slug, url = _project_with_pdf(client, name="Rename lab")
        note_id = client.post(url).json()["note_id"]
        link = f"[paper](/api/projects/{slug}/attachments/attention.pdf?folder=papers)"
        other = client.post(f"/api/projects/{slug}/items", json={"type": "knowledge", "title": "Links"}).json()["id"]
        client.put(f"/api/projects/{slug}/items/{other}", json={"body": link})

        base = f"/api/projects/{slug}/attachments"
        res = client.put(f"{base}/attention.pdf/filename?folder=papers", json={"filename": "Vaswani 2017.pdf"})
        assert res.status_code == 200, res.text
        assert res.json()["filename"] == "Vaswani-2017.pdf"  # extension kept, name sanitized like an upload

        assert client.get(f"{base}/attention.pdf?folder=papers").status_code == 404
        assert client.get(f"{base}/Vaswani-2017.pdf?folder=papers").status_code == 200
        assert client.get(f"{base}/Vaswani-2017.pdf/reading?folder=papers").json()["note_id"] == note_id
        assert client.get(f"/api/projects/{slug}/items/{note_id}").json()["metadata"]["pdf"] == "Vaswani-2017.pdf"
        assert "/attachments/Vaswani-2017.pdf?folder=papers" in client.get(f"/api/projects/{slug}/items/{other}").json()["body"]

        client.post(base, data={"folder": "papers"}, files={"file": ("other.pdf", PAPER)})
        assert client.put(f"{base}/other.pdf/filename?folder=papers", json={"filename": "Vaswani-2017"}).status_code == 409


def test_highlights_are_kept_beside_the_pdf_and_exported_into_a_copy():
    import io

    from pypdf import PdfReader

    client = TestClient(main.app)
    with client:
        slug, url = _project_with_pdf(client, name="Highlight lab")
        base = url.replace("/reading?", "/highlights?")
        rects = [[72, 700, 300, 724], [72, 676, 200, 700]]
        assert client.post(base, json={"page": 1, "rects": rects, "color": "purple"}).status_code == 400
        assert client.post(base, json={"page": 1, "rects": []}).status_code == 400
        marks = client.post(base, json={"page": 1, "rects": rects, "text": "Attention Is All You Need"}).json()
        assert len(marks) == 1 and marks[0]["mine"] and marks[0]["color"] == "yellow" and marks[0]["author"] == "lia"
        hid = marks[0]["id"]
        one = base.replace("/highlights?", f"/highlights/{hid}?")
        marks = client.put(one, json={"comment": "The title, worth quoting", "color": "green"}).json()
        assert marks[0]["comment"] == "The title, worth quoting" and marks[0]["color"] == "green"

        # the PDF itself is untouched; the highlights are a file beside it
        folder = next(config.project_dir(slug).rglob("papers"))
        assert (folder / "attention.pdf").read_bytes() == PAPER
        assert "attention.pdf:" in (folder / ".highlights.yml").read_text()

        # someone else sees it but can't change it
        client.post(f"/api/projects/{slug}/members", json={"username": "ana", "role": "editor"})
        ana = TestClient(main.app)
        with ana:
            ana.post("/api/login", json={"username": "ana"})
            assert ana.get(base).json()[0]["mine"] is False
            assert ana.put(one, json={"comment": "mine now"}).status_code == 403
            assert ana.delete(one).status_code == 403

        # the export writes it into a copy, as a standard highlight annotation
        res = client.get(url.replace("/reading?", "/annotated?"))
        assert res.status_code == 200 and "attention-annotated.pdf" in res.headers["content-disposition"]
        annots = [a.get_object() for a in PdfReader(io.BytesIO(res.content)).pages[0]["/Annots"]]
        assert annots[0]["/Subtype"] == "/Highlight"
        assert annots[0]["/Contents"] == "The title, worth quoting" and annots[0]["/T"] == "lia"
        assert len(annots[0]["/QuadPoints"]) == 16

        # they follow a rename, and go when the PDF goes
        attachments = f"/api/projects/{slug}/attachments"
        client.put(f"{attachments}/attention.pdf/filename?folder=papers", json={"filename": "vaswani"})
        assert len(client.get(f"{attachments}/vaswani.pdf/highlights?folder=papers").json()) == 1
        client.delete(f"{attachments}/vaswani.pdf?folder=papers")
        assert not (folder / ".highlights.yml").exists()
