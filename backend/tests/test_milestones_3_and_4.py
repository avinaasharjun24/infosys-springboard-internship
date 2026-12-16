import time
from datetime import datetime, timezone
from unittest.mock import patch
from fastapi.testclient import TestClient

from app.main import app
from app.gemini_service import gemini_service
from app.knowledge import get_kb

client = TestClient(app)


SCENARIOS = [
    {
        "name": "Java OutOfMemoryError",
        "payload": {
            "title": "JVM crashes with OutOfMemoryError: Java heap space during AST indexing",
            "project": "Eclipse JDT",
            "component": "Core",
            "description": "Indexing a large workspace triggers java.lang.OutOfMemoryError and crashes the build.",
            "logs": (
                "java.lang.OutOfMemoryError: Java heap space\n"
                "\tat java.base/java.util.Arrays.copyOf(Arrays.java:3512)\n"
                "\tat org.eclipse.jdt.internal.core.search.indexing.IndexManager.indexAll(IndexManager.java:412)"
            ),
        },
        "expected_exception": "OutOfMemoryError",
        "expected_severity": "High",
    },
    {
        "name": "NullPointerException",
        "payload": {
            "title": "NullPointerException in SourceTypeBinding.resolveTypesFor",
            "project": "Eclipse JDT",
            "component": "Core",
            "description": "Compiler throws NPE when resolving generic inner classes.",
            "logs": (
                "java.lang.NullPointerException: Cannot read field \"methods\" because \"binding\" is null\n"
                "\tat org.eclipse.jdt.internal.compiler.lookup.SourceTypeBinding.resolveTypesFor(SourceTypeBinding.java:1770)\n"
                "\tat org.eclipse.jdt.internal.compiler.lookup.ParameterizedTypeBinding.methods(ParameterizedTypeBinding.java:951)"
            ),
        },
        "expected_exception": "NullPointerException",
        "expected_severity": "High",
    },
    {
        "name": "ArrayIndexOutOfBoundsException",
        "payload": {
            "title": "ArrayIndexOutOfBoundsException in Parser.consumeMethodInvocation",
            "project": "Eclipse JDT",
            "component": "Core",
            "description": "Parsing malformed varargs expression throws ArrayIndexOutOfBoundsException.",
            "logs": (
                "java.lang.ArrayIndexOutOfBoundsException: Index 4 out of bounds for length 4\n"
                "\tat org.eclipse.jdt.internal.compiler.parser.Parser.consumeMethodInvocationName(Parser.java:5120)"
            ),
        },
        "expected_exception": "ArrayIndexOutOfBoundsException",
        "expected_severity": "High",
    },
    {
        "name": "Compilation or syntax error",
        "payload": {
            "title": "Internal compiler error and compilation failure on sealed switch pattern",
            "project": "Eclipse JDT",
            "component": "Core",
            "description": "Batch compiler reports syntax/compilation failure on valid Java 21 switch expression.",
            "logs": (
                "org.eclipse.jdt.internal.compiler.problem.AbortCompilation: Syntax error on token \"when\", delete this token\n"
                "\tat org.eclipse.jdt.internal.compiler.Compiler.compile(Compiler.java:480)"
            ),
        },
        "expected_exception": "AbortCompilation",
        "expected_severity": "High",
    },
    {
        "name": "Database connection or timeout failure",
        "payload": {
            "title": "SQLTimeoutException when persisting build metrics to PostgreSQL",
            "project": "Eclipse JDT",
            "component": "Debug",
            "description": "Connection pool times out waiting for PostgreSQL socket response during debug telemetry flush.",
            "logs": (
                "java.sql.SQLTimeoutException: Connection timed out after 30000 ms\n"
                "\tat org.postgresql.jdbc.PgStatement.executeInternal(PgStatement.java:490)\n"
                "Caused by: java.net.SocketTimeoutException: Read timed out\n"
                "\tat java.base/sun.nio.ch.NioSocketImpl.timedRead(NioSocketImpl.java:283)"
            ),
        },
        "expected_exception": "SQLTimeoutException",
        "expected_severity": "Medium",
    },
]


def test_five_e2e_bug_scenarios_and_latency():
    latencies_ms = []
    for scenario in SCENARIOS:
        t0 = time.perf_counter()
        create_res = client.post("/api/bugs", json=scenario["payload"])
        assert create_res.status_code == 200, scenario["name"]
        sub_id = create_res.json()["id"]

        run_res = client.post(f"/api/analyses/{sub_id}/run")
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        latencies_ms.append((scenario["name"], elapsed_ms))
        assert run_res.status_code == 200, scenario["name"]
        data = run_res.json()

        assert data["status"] == "completed"
        assert data["triage"]["severity"] == scenario["expected_severity"]
        assert scenario["expected_exception"] in (data["log_analysis"]["exception_type"] or "")
        assert data["root_cause_hypothesis"]
        assert data["root_cause_confidence"] is not None
        assert len(data["remediation_recommendations"]) >= 1
        assert len(data["validation_steps"]) >= 1
        assert "duplicate_analysis" in data
        assert len(data["agent_executions"]) == 8

    assert all(ms > 0 for _, ms in latencies_ms)


def test_malformed_input_and_edge_cases():
    # Missing/too short fields -> 422
    bad_res = client.post("/api/bugs", json={"title": "ab", "description": "short"})
    assert bad_res.status_code == 422

    # Report without stack trace -> insufficient_log_evidence & low confidence root cause
    no_trace = client.post("/api/bugs", json={
        "title": "Slow UI refresh when switching perspectives",
        "description": "Switching from Java to Debug perspective feels sluggish on large monitors.",
        "component": "UI",
        "logs": "",
    })
    assert no_trace.status_code == 200
    sub_id = no_trace.json()["id"]
    run_res = client.post(f"/api/analyses/{sub_id}/run")
    assert run_res.status_code == 200
    detail = run_res.json()
    assert detail["log_analysis"]["status"] == "insufficient_log_evidence"
    assert "Insufficient evidence" in detail["root_cause_hypothesis"] or detail["root_cause_confidence"] <= 0.70

    # Malformed non-stack-trace logs
    malformed = client.post("/api/bugs", json={
        "title": "Weird behavior in editor hover",
        "description": "Hover tooltip disappears quickly when moving cursor.",
        "component": "UI",
        "logs": "random unstructured text without any markers 12345",
    })
    assert malformed.status_code == 200
    m_id = malformed.json()["id"]
    m_run = client.post(f"/api/analyses/{m_id}/run").json()
    assert m_run["log_analysis"]["status"] == "malformed_logs"


def test_gemini_failure_and_retrieval_failure_resilience():
    sub = client.post("/api/bugs", json={
        "title": "NPE in ASTRewrite during quick fix",
        "description": "Quick fix throws NullPointerException when AST node parent is null.",
        "component": "Core",
        "logs": "java.lang.NullPointerException\n\tat org.eclipse.jdt.core.dom.rewrite.ASTRewrite.replace(ASTRewrite.java:210)",
    }).json()
    sub_id = sub["id"]

    # Simulate Gemini configured but failing/timing out AND Qdrant search failing
    with patch.object(type(gemini_service), "is_configured", new=True), \
         patch.object(gemini_service, "triage_defect", return_value=None), \
         patch.object(gemini_service, "analyze_logs", return_value=None), \
         patch.object(gemini_service, "synthesize_root_cause_and_remediation", return_value=None), \
         patch.object(get_kb(), "search", side_effect=RuntimeError("Qdrant unavailable")):
        res = client.post(f"/api/analyses/{sub_id}/run")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "completed"
        assert data["triage"]["classification_source"] == "deterministic_expert"
        assert data["log_analysis"]["analysis_source"] == "deterministic_parser"
        assert data["root_cause_hypothesis"]


def test_kb_growth_approval_idempotency_and_retrieval():
    # Create and run a completed submission
    sub = client.post("/api/bugs", json={
        "title": "UniqueCacheLeakException in WorkspaceIndexCache",
        "description": "WorkspaceIndexCache retains closed project classloaders causing heap exhaustion.",
        "component": "Core",
        "logs": "java.lang.OutOfMemoryError: WorkspaceIndexCache leak\n\tat org.eclipse.jdt.internal.core.WorkspaceIndexCache.put(WorkspaceIndexCache.java:88)",
    }).json()
    sub_id = sub["id"]
    run_res = client.post(f"/api/analyses/{sub_id}/run")
    assert run_res.status_code == 200

    # Unconfirmed approval must fail
    unconfirmed = client.post(f"/api/knowledge/growth/approve/{sub_id}", json={
        "confirmed": False,
        "root_cause": "Strong reference held in WorkspaceIndexCache map.",
        "resolution": "Replaced HashMap with WeakHashMap keyed by project.",
        "confirmed_fix": "Updated WorkspaceIndexCache.java to evict closed projects.",
    })
    assert unconfirmed.status_code == 400

    # Incomplete fields must fail
    incomplete = client.post(f"/api/knowledge/growth/approve/{sub_id}", json={
        "confirmed": True,
        "root_cause": "too short",
        "resolution": "too short",
        "confirmed_fix": "too short",
    })
    assert incomplete.status_code == 422

    # Valid approval must succeed and index
    approved = client.post(f"/api/knowledge/growth/approve/{sub_id}", json={
        "confirmed": True,
        "root_cause": "WorkspaceIndexCache held strong references to closed project classloaders.",
        "resolution": "Evict project entries on IResourceChangeEvent.PRE_CLOSE.",
        "confirmed_fix": "Added PRE_CLOSE listener in WorkspaceIndexCache.java:88 and regression test.",
        "approved_by": "mentor-reviewer",
    })
    assert approved.status_code == 200
    assert approved.json()["status"] == "indexed"

    # Retrying same approval must be idempotent
    retry = client.post(f"/api/knowledge/growth/approve/{sub_id}", json={
        "confirmed": True,
        "root_cause": "WorkspaceIndexCache held strong references to closed project classloaders.",
        "resolution": "Evict project entries on IResourceChangeEvent.PRE_CLOSE.",
        "confirmed_fix": "Added PRE_CLOSE listener in WorkspaceIndexCache.java:88 and regression test.",
    })
    assert retry.status_code == 200
    assert retry.json()["status"] == "already_indexed"

    # Newly indexed record must be retrievable via semantic search
    search_res = client.post("/api/knowledge/search", json={
        "query": "WorkspaceIndexCache retains closed project classloaders",
        "limit": 5,
        "min_score": 0.30,
    })
    assert search_res.status_code == 200
    hits = search_res.json()["results"]
    assert any(h["source_id"] == approved.json()["source_id"] for h in hits)

    # Verify growth listing includes the record
    list_res = client.get("/api/knowledge/growth")
    assert list_res.status_code == 200
    assert any(r["submission_id"] == sub_id and r["indexed"] is True for r in list_res.json())


def test_analytics_filters_and_same_day_date_to():
    today = datetime.now(timezone.utc).date().isoformat()
    all_res = client.get("/api/analytics/defect-patterns")
    assert all_res.status_code == 200
    all_data = all_res.json()
    assert all_data["total_analyzed"] >= 5

    # Same-day date_from & date_to should include today's submissions
    today_res = client.get(f"/api/analytics/defect-patterns?date_from={today}&date_to={today}")
    assert today_res.status_code == 200
    assert today_res.json()["total_analyzed"] >= 5

    # Component + exception filter
    oom_res = client.get("/api/analytics/defect-patterns?component=Core&exception_type=OutOfMemoryError")
    assert oom_res.status_code == 200
    oom_data = oom_res.json()
    assert oom_data["total_analyzed"] >= 1
    assert all("OutOfMemoryError" in r["exception_type"] for r in oom_data["records"])

    # Invalid date format -> 400
    bad_date = client.get("/api/analytics/defect-patterns?date_from=not-a-date")
    assert bad_date.status_code == 400
