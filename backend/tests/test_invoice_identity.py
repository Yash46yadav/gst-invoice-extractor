"""An old mixed-invoice extraction remains blocked after correction."""
import json
from fastapi.testclient import TestClient
from backend.app.models.db import engine, execute
from backend.app.review_main import app
from test_access_boundaries import access_context  # noqa: F401
from test_gst_validation import invoice  # noqa: F401


def test_mixed_source_cannot_be_approved_or_exported_after_correction(access_context, invoice):
    ctx = access_context
    with engine.begin() as conn:
        execute(conn, """INSERT INTO extraction_results
          (workspace_id,invoice_id,document,findings,pages,reason,model_version,rules_version)
          VALUES (:w,:i,CAST(:d AS jsonb),CAST(:f AS jsonb),'[]','PARTIAL_EXTRACTION','fixture','fixture')
        """, w=ctx['workspace'], i=ctx['invoice'], d=json.dumps(invoice),
            f=json.dumps([{'rule_id': 'PAGE_CONFLICT', 'path': '/invoice_no', 'severity': 'error'}]))
    path = f"/api/v1/workspaces/{ctx['workspace']}/invoices/{ctx['invoice']}"
    with TestClient(app) as client:
        saved = client.put(path + '/draft', headers=ctx['member'], json={'document': invoice, 'base_revision': 0})
        assert saved.status_code == 200
        response = client.post(path + '/approve', headers=ctx['member'], json={'base_revision': 1})
        assert response.status_code == 422
        assert response.json()['code'] == 'MULTIPLE_INVOICES'
        with engine.begin() as conn:
            execute(conn, "UPDATE jobs SET status='approved',approved_revision=1 WHERE workspace_id=:w AND invoice_id=:i",
                    w=ctx['workspace'], i=ctx['invoice'])
        assert client.get(path + '/export?revision=1', headers=ctx['member']).json()['code'] == 'MULTIPLE_INVOICES'
