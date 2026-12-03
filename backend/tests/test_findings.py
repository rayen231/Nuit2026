import pytest

from app import db
from app.config import get_settings
from app.findings import service as fs
from document_engine.canonical import CanonicalDocument, DocumentInfo, ElementBuilder


def canon():
    b = ElementBuilder()
    b.add("heading", "Budget", level=1)
    b.add("paragraph", "Le budget total est de 48 000 euros.", page=2, locator="Page 2, paragraph 1")
    return CanonicalDocument(info=DocumentInfo(source_format="md", families=["textual"]), elements=b.elements)


@pytest.fixture
def doc_id(client):
    return client.post("/documents/upload", files={"file": ("a.md", b"# Titre\n\nUn texte suffisamment long pour le test de langue.")}).json()["id"]


def test_quote_must_exist_verbatim_but_whitespace_insensitive(doc_id):
    get_settings()
    ok = fs.FindingIn(description="Montant contradictoire", severity="high",
                      evidence=[fs.EvidenceIn(element_id="e0002", quote="budget  total est de 48 000 EUROS")])
    f = fs.create_finding(doc_id, canon(), ok, "t1", "textual_document")
    assert f["evidence"][0]["verified"] and f["evidence"][0]["location"] == "Page 2, paragraph 1"
    for bad in (fs.EvidenceIn(element_id="e0002", quote="budget de 52 500 euros"),
                fs.EvidenceIn(element_id="e9999", quote="whatever text")):
        with pytest.raises(fs.FindingError):
            fs.create_finding(doc_id, canon(), fs.FindingIn(description="Inventé !", evidence=[bad]), None, "a")
    assert len(fs.list_findings(doc_id)) == 1


def test_status_change_is_audited(doc_id):
    f = fs.create_finding(doc_id, canon(), fs.FindingIn(
        description="Total à vérifier", evidence=[fs.EvidenceIn(element_id="e0002", quote="48 000 euros")]), None, "a")
    assert fs.set_status(f["id"], "dismissed")["status"] == "dismissed"
    with db.read() as conn:
        n = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='finding_status_changed'").fetchone()[0]
    assert n == 1


def test_weak_model_labels_are_normalised_not_rejected():
    f = fs.FindingIn(finding_type="Date Inconsistency", severity="Élevée", description="Incohérence de dates",
                     evidence=[fs.EvidenceIn(element_id="e0002", quote="48 000 euros")])
    assert f.finding_type == "other" and f.severity == "high"
    assert fs.FindingIn(finding_type="Missing-Info", description="Section manquante",
                        evidence=[fs.EvidenceIn(element_id="e0002", quote="abc")]).finding_type == "missing_info"
