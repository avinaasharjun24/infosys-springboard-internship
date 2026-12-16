import json
import logging
import operator
import time
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, TypedDict, Annotated
from langgraph.graph import StateGraph, END
from sqlalchemy.orm import Session

from .config import settings
from .triage_agent import triage_agent
from .log_agent import log_analysis_agent
from .knowledge import get_kb
from .gemini_service import gemini_service
from .models import (
    BugSubmission,
    AgentExecution,
    TriageResult,
    LogAnalysisResult,
    HistoricalDefectReference,
    FinalAnalysisResult,
    Analysis
)

logger = logging.getLogger("defectiq.orchestrator")


class DefectWorkflowState(TypedDict, total=False):
    submission_id: Optional[int]
    title: str
    project: str
    component: str
    description: str
    expected_behavior: str
    actual_behavior: str
    logs: str
    normalized_text: str
    triage: Dict[str, Any]
    log_analysis: Dict[str, Any]
    historical_matches: List[Dict[str, Any]]
    duplicate_analysis: Dict[str, Any]
    root_cause: Dict[str, Any]
    remediation: Dict[str, Any]
    ai_remediation: Dict[str, Any]
    agent_executions: Annotated[List[Dict[str, Any]], operator.add]
    errors: Annotated[List[str], operator.add]
    status: str


# -------------------------------------------------------------------------
# Workflow Node Implementations
# -------------------------------------------------------------------------

def normalize_input_node(state: DefectWorkflowState) -> Dict[str, Any]:
    """Step 1: Sanitize and normalize defect text and technical evidence."""
    t0 = time.perf_counter()
    title = (state.get("title") or "").strip()
    desc = (state.get("description") or "").strip()
    exp = (state.get("expected_behavior") or "").strip()
    act = (state.get("actual_behavior") or "").strip()
    logs = (state.get("logs") or "").strip()

    normalized = f"{title}\n{desc}"
    if exp:
        normalized += f"\nExpected: {exp}"
    if act:
        normalized += f"\nActual: {act}"

    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "normalized_text": normalized,
        "agent_executions": [{
            "agent_name": "input_normalization",
            "status": "completed",
            "execution_order": 1,
            "is_parallel": False,
            "duration_ms": duration_ms,
            "output_summary": f"Normalized defect input ({len(normalized)} chars). Logs present: {bool(logs)}.",
            "raw_output_json": json.dumps({"normalized_chars": len(normalized), "has_logs": bool(logs)})
        }]
    }


def triage_node(state: DefectWorkflowState) -> Dict[str, Any]:
    """Step 2A (Parallel): Triage Agent identifies severity, priority, component."""
    t0 = time.perf_counter()
    try:
        triage_out = triage_agent.classify(
            title=state.get("title", ""),
            description=state.get("description", ""),
            logs=state.get("logs", ""),
            component=state.get("component", ""),
            historical_matches=state.get("historical_matches", [])
        )
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        triage_dict = triage_out.model_dump()
        return {
            "triage": triage_dict,
            "agent_executions": [{
                "agent_name": "triage_agent",
                "status": "completed",
                "execution_order": 2,
                "is_parallel": True,
                "duration_ms": duration_ms,
                "output_summary": f"Severity: {triage_out.severity} | Priority: {triage_out.priority} | Component: {triage_out.affected_component} (Conf: {triage_out.confidence:.2f})",
                "raw_output_json": json.dumps(triage_dict)
            }]
        }
    except Exception as exc:
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        logger.error(f"Triage agent node failed: {exc}")
        return {
            "errors": [f"Triage Agent error: {exc}"],
            "agent_executions": [{
                "agent_name": "triage_agent",
                "status": "failed",
                "execution_order": 2,
                "is_parallel": True,
                "duration_ms": duration_ms,
                "output_summary": "Triage Agent execution encountered an error.",
                "error_message": str(exc),
                "raw_output_json": "{}"
            }]
        }


def log_analysis_node(state: DefectWorkflowState) -> Dict[str, Any]:
    """Step 2B (Parallel): Log Analysis Agent examines stack traces and error messages."""
    t0 = time.perf_counter()
    try:
        log_out = log_analysis_agent.analyze(
            logs=state.get("logs", ""),
            title=state.get("title", ""),
            description=state.get("description", "")
        )
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        log_dict = log_out.model_dump()
        summary = (
            f"Exception: {log_out.exception_type or 'None'} | Failure: {log_out.failure_point or 'N/A'}"
            if log_out.has_logs else "No log content provided (insufficient_log_evidence)."
        )
        return {
            "log_analysis": log_dict,
            "agent_executions": [{
                "agent_name": "log_analysis_agent",
                "status": "completed",
                "execution_order": 2,
                "is_parallel": True,
                "duration_ms": duration_ms,
                "output_summary": summary,
                "raw_output_json": json.dumps(log_dict)
            }]
        }
    except Exception as exc:
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        logger.error(f"Log analysis node failed: {exc}")
        return {
            "errors": [f"Log Analysis Agent error: {exc}"],
            "agent_executions": [{
                "agent_name": "log_analysis_agent",
                "status": "failed",
                "execution_order": 2,
                "is_parallel": True,
                "duration_ms": duration_ms,
                "output_summary": "Log Analysis Agent execution failed.",
                "error_message": str(exc),
                "raw_output_json": "{}"
            }]
        }


def merge_outputs_node(state: DefectWorkflowState) -> Dict[str, Any]:
    """Step 3: Synchronize and safely merge parallel triage and log findings."""
    t0 = time.perf_counter()
    triage = state.get("triage", {})
    logs = state.get("log_analysis", {})

    merged_summary = (
        f"Merged: Component={triage.get('affected_component', 'Unknown')} | "
        f"Severity={triage.get('severity', 'Medium')} | "
        f"Exception={logs.get('exception_type', 'None')}"
    )
    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "agent_executions": [{
            "agent_name": "structured_output_merge",
            "status": "completed",
            "execution_order": 3,
            "is_parallel": False,
            "duration_ms": duration_ms,
            "output_summary": merged_summary,
            "raw_output_json": json.dumps({"merged": True})
        }]
    }


def historical_retrieval_node(state: DefectWorkflowState) -> Dict[str, Any]:
    """Step 4: Retrieve historical defects from Qdrant vector store with RAG."""
    t0 = time.perf_counter()
    title = state.get("title", "")
    desc = state.get("description", "")
    triage = state.get("triage", {})
    log_analysis = state.get("log_analysis", {})

    # Construct rich technical query containing exception type & failure point
    query_parts = [title]
    if desc:
        query_parts.append(desc[:300])
    if log_analysis.get("exception_type"):
        query_parts.append(f"exception: {log_analysis['exception_type']}")
    if log_analysis.get("failure_point"):
        query_parts.append(f"failure: {log_analysis['failure_point']}")

    full_query = " ".join(query_parts)
    component = triage.get("affected_component")

    matches = []
    try:
        kb = get_kb()
        matches = kb.search(query=full_query, limit=6, component=component)
        if not matches and component:
            # Fallback search without component filter if no hits returned
            matches = kb.search(query=full_query, limit=6, component=None)
    except Exception as exc:
        logger.warning(f"RAG retrieval node error: {exc}")

    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "historical_matches": matches,
        "agent_executions": [{
            "agent_name": "historical_retrieval",
            "status": "completed",
            "execution_order": 4,
            "is_parallel": False,
            "duration_ms": duration_ms,
            "output_summary": f"Retrieved {len(matches)} historical defects from Eclipse JDT knowledge base.",
            "raw_output_json": json.dumps({"count": len(matches), "top_matches": [m.get("source_id") for m in matches[:3]]})
        }]
    }


def duplicate_detection_node(state: DefectWorkflowState) -> Dict[str, Any]:
    """Rank semantic candidates and distinguish likely duplicates, related context, and unrelated hits."""
    t0 = time.perf_counter()
    matches = state.get("historical_matches", [])
    dup_threshold = settings.duplicate_similarity_threshold
    rel_threshold = settings.related_similarity_threshold
    ranked = []
    for match in matches:
        score = float(match.get("similarity_score", 0.0) or 0.0)
        is_duplicate = bool(score >= dup_threshold or (match.get("is_duplicate") and match.get("dupe_of")))
        if is_duplicate:
            match_type = "likely_duplicate"
        elif score >= rel_threshold:
            match_type = "related_context"
        else:
            match_type = "unrelated"
        ranked.append({**match, "is_duplicate": is_duplicate, "match_type": match_type})
    ranked.sort(key=lambda item: float(item.get("similarity_score", 0.0)), reverse=True)
    top_duplicate = next((m for m in ranked if m["is_duplicate"]), None)
    related_count = sum(1 for m in ranked if m["match_type"] == "related_context")
    if top_duplicate:
        reason = f"Likely duplicate candidate {top_duplicate.get('source_id')} at {float(top_duplicate.get('similarity_score', 0.0))*100:.1f}% similarity."
    elif related_count > 0:
        reason = f"No candidate crossed the {dup_threshold:.0%} likely-duplicate threshold; {related_count} related match(es) retained as supporting context."
    else:
        reason = f"No meaningful duplicate or related matches found (below {rel_threshold:.0%} similarity)."
    duplicate_info = {
        "is_duplicate": bool(top_duplicate),
        "duplicate_of_id": str(top_duplicate.get("source_id")) if top_duplicate else None,
        "confidence": float(top_duplicate.get("similarity_score", 0.0)) if top_duplicate else 0.0,
        "threshold": dup_threshold,
        "related_threshold": rel_threshold,
        "reason": reason,
        "candidates": ranked[:6]
    }
    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {"duplicate_analysis": duplicate_info, "historical_matches": ranked, "agent_executions": [{
        "agent_name": "duplicate_detection", "status": "completed", "execution_order": 5,
        "is_parallel": False, "duration_ms": duration_ms, "output_summary": duplicate_info["reason"],
        "raw_output_json": json.dumps(duplicate_info)
    }]}


def root_cause_node(state: DefectWorkflowState) -> Dict[str, Any]:
    """Step 6: Synthesize evidence-backed root cause hypothesis."""
    t0 = time.perf_counter()
    title = state.get("title", "")
    desc = state.get("description", "")
    triage = state.get("triage", {})
    logs = state.get("log_analysis", {})
    matches = state.get("historical_matches", [])

    evidence = []
    if logs.get("exception_type"):
        evidence.append(f"Observed exception: {logs['exception_type']}")
    if logs.get("failure_point"):
        evidence.append(f"Observed failure frame: {logs['failure_point']}")
    for m in matches[:3]:
        evidence.append(f"Historical {m.get('source_id')} ({float(m.get('similarity_score', 0.0))*100:.1f}%): {m.get('summary')}")

    # If Gemini is configured, use grounded AI synthesis
    if gemini_service.is_configured:
        ai_res = gemini_service.synthesize_root_cause_and_remediation(
            title=title,
            description=desc,
            triage=triage,
            log_analysis=logs,
            historical_evidence=matches
        )
        if ai_res and ai_res.get("root_cause_hypothesis"):
            duration_ms = round((time.perf_counter() - t0) * 1000, 2)
            return {
                "root_cause": {
                    "hypothesis": ai_res["root_cause_hypothesis"],
                    "confidence": float(ai_res.get("overall_confidence", 0.85)),
                    "evidence": evidence
                },
                "ai_remediation": {
                    "recommendations": ai_res.get("remediation_recommendations", []),
                    "validation_steps": ai_res.get("validation_steps", [])
                },
                "agent_executions": [{
                    "agent_name": "root_cause_agent",
                    "status": "completed",
                    "execution_order": 6,
                    "is_parallel": False,
                    "duration_ms": duration_ms,
                    "output_summary": ai_res["root_cause_hypothesis"][:140] + "...",
                    "raw_output_json": json.dumps(ai_res)
                }]
            }

    # Deterministic Expert Synthesis (distinguishes observed facts from inferred hypotheses)
    if logs.get("failure_point") and logs.get("exception_type"):
        hypothesis = (
            f"Observed fact: {logs['exception_type']} occurred at {logs['failure_point']}. "
            f"Inferred hypothesis: The defect likely stems from unhandled edge-case state or missing validation along this execution path in {triage.get('affected_component', 'Core')}; source-level inspection is required to confirm."
        )
        confidence = 0.82
    elif logs.get("exception_type"):
        hypothesis = (
            f"Observed fact: {logs['exception_type']} was reported without a complete stack frame. "
            f"Inferred hypothesis: Failure is likely triggered in {triage.get('affected_component', 'Core')}, but exact code location requires full stack trace."
        )
        confidence = 0.68
    elif matches:
        top = matches[0]
        hypothesis = (
            f"Observed fact: No stack trace failure frame was extracted, but semantic retrieval matched {top.get('source_id')} "
            f"({top.get('summary')}, Resolution: {top.get('resolution') or 'Unresolved'}). "
            f"Inferred hypothesis: Symptoms may share a similar cause in {triage.get('affected_component', 'Core')}."
        )
        confidence = 0.62
    else:
        hypothesis = (
            f"Insufficient evidence: Defect classified as {triage.get('severity', 'Medium')} severity in {triage.get('affected_component', 'Core')}, "
            "but neither stack trace coordinates nor matching historical defects are available to formulate a reliable root cause hypothesis."
        )
        confidence = 0.40

    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    rc_result = {
        "hypothesis": hypothesis,
        "confidence": confidence,
        "evidence": evidence
    }
    return {
        "root_cause": rc_result,
        "agent_executions": [{
            "agent_name": "root_cause_agent",
            "status": "completed",
            "execution_order": 6,
            "is_parallel": False,
            "duration_ms": duration_ms,
            "output_summary": hypothesis[:140] + "...",
            "raw_output_json": json.dumps(rc_result)
        }]
    }


def remediation_node(state: DefectWorkflowState) -> Dict[str, Any]:
    """Step 7: Formulate exception-aware remediation recommendations and validation steps."""
    t0 = time.perf_counter()
    triage = state.get("triage", {})
    logs = state.get("log_analysis", {})
    matches = state.get("historical_matches", [])
    exc_type = (logs.get("exception_type") or "").lower()

    ai_remediation = state.get("ai_remediation", {})
    recommendations = list(ai_remediation.get("recommendations", []))[:4]
    validation_steps = list(ai_remediation.get("validation_steps", [])) or [
        "Create an isolated regression test reproducing the failure scenario.",
        f"Run unit test suite for affected component ({triage.get('affected_component', 'Core')}).",
        "Verify behavior under boundary inputs and concurrent execution."
    ]

    # Incorporate fixes from confirmed KB records or historical FIXED issues
    for m in matches:
        if m.get("confirmed_fix"):
            recommendations.append(
                f"Apply verified KB fix from {m.get('source_id')}: {m.get('confirmed_fix')} (Developer verification required)"
            )
            break
    fixed_matches = [m for m in matches if m.get("resolution") == "FIXED" and not m.get("confirmed_fix")]
    for m in fixed_matches[:2]:
        recommendations.append(
            f"Review historical resolution pattern in JDT-{m.get('source_id')}: '{m.get('summary')}' (Developer verification required)."
        )

    if not recommendations:
        if "outofmemoryerror" in exc_type:
            recommendations.append("Profile heap allocations and retain-graph references around the failing operation; bound cache/collection growth (Developer verification required).")
        elif "nullpointerexception" in exc_type:
            recommendations.append(f"Add defensive null/state validation and inspect object lifecycle at {logs.get('failure_point') or 'the failing call site'} (Developer verification required).")
        elif "arrayindexoutofboundsexception" in exc_type or "indexoutofboundsexception" in exc_type:
            recommendations.append(f"Add explicit bounds checking before indexing collections/arrays at {logs.get('failure_point') or 'the failing frame'} (Developer verification required).")
        elif "sql" in exc_type or "timeout" in exc_type or "connect" in exc_type:
            recommendations.append("Verify connection pool limits, query/socket timeouts, and retry/circuit-breaker handling (Developer verification required).")
        elif logs.get("failure_point"):
            recommendations.append(f"Inspect input validation and state transitions at {logs['failure_point']} before modifying code (Developer verification required).")
        else:
            recommendations.append(f"Gather full stack trace/reproduction steps and review recent changes in {triage.get('affected_component', 'Core')} (Developer verification required).")

    recommendations = [
        r if "verification" in r.lower() else f"{r} (Developer verification required)"
        for r in recommendations
    ]

    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    rem_result = {
        "recommendations": recommendations,
        "validation_steps": validation_steps
    }
    return {
        "remediation": rem_result,
        "agent_executions": [{
            "agent_name": "remediation_agent",
            "status": "completed",
            "execution_order": 7,
            "is_parallel": False,
            "duration_ms": duration_ms,
            "output_summary": f"Generated {len(recommendations)} recommendations and {len(validation_steps)} validation steps.",
            "raw_output_json": json.dumps(rem_result)
        }]
    }


# -------------------------------------------------------------------------
# LangGraph Workflow Construction
# -------------------------------------------------------------------------

def build_workflow_graph():
    """
    Construct the intended multi-agent LangGraph workflow:
    Input Normalization -> Parallel [Triage Agent || Log Analysis Agent] ->
    Merge Outputs -> Historical Defect Retrieval -> Duplicate Detection ->
    Root Cause -> Remediation -> END
    """
    graph = StateGraph(DefectWorkflowState)

    # Register all nodes
    graph.add_node("normalize_input", normalize_input_node)
    graph.add_node("triage", triage_node)
    graph.add_node("log_analysis", log_analysis_node)
    graph.add_node("merge_outputs", merge_outputs_node)
    graph.add_node("historical_retrieval", historical_retrieval_node)
    graph.add_node("duplicate_detection", duplicate_detection_node)
    graph.add_node("root_cause", root_cause_node)
    graph.add_node("remediation", remediation_node)

    # Set Entry Point
    graph.set_entry_point("normalize_input")

    # Parallel Fan-Out: normalize_input triggers BOTH triage and log_analysis concurrently
    graph.add_edge("normalize_input", "triage")
    graph.add_edge("normalize_input", "log_analysis")

    # Parallel Fan-In: Both triage and log_analysis converge into merge_outputs
    graph.add_edge("triage", "merge_outputs")
    graph.add_edge("log_analysis", "merge_outputs")

    # Sequential Downstream Pipeline
    graph.add_edge("merge_outputs", "historical_retrieval")
    graph.add_edge("historical_retrieval", "duplicate_detection")
    graph.add_edge("duplicate_detection", "root_cause")
    graph.add_edge("root_cause", "remediation")
    graph.add_edge("remediation", END)

    return graph.compile()


# Compiled LangGraph Workflow singleton
defectiq_workflow = build_workflow_graph()


# -------------------------------------------------------------------------
# Execution & Persistence Engine
# -------------------------------------------------------------------------

def execute_and_persist_workflow(
    submission: BugSubmission,
    db: Session
) -> Dict[str, Any]:
    """Execute LangGraph workflow, persist all intermediate agent executions and structured results."""
    submission.status = "processing"
    db.commit()

    initial_state: DefectWorkflowState = {
        "submission_id": submission.id,
        "title": submission.title,
        "project": submission.project,
        "component": submission.component,
        "description": submission.description,
        "expected_behavior": submission.expected_behavior,
        "actual_behavior": submission.actual_behavior,
        "logs": submission.raw_logs,
        "agent_executions": [],
        "errors": [],
    }

    try:
        final_state = defectiq_workflow.invoke(initial_state)

        # 1. Persist Agent Executions
        for exec_data in final_state.get("agent_executions", []):
            agent_exec = AgentExecution(
                submission_id=submission.id,
                agent_name=exec_data["agent_name"],
                status=exec_data["status"],
                execution_order=exec_data["execution_order"],
                is_parallel=exec_data["is_parallel"],
                duration_ms=exec_data["duration_ms"],
                output_summary=exec_data.get("output_summary", ""),
                raw_output_json=exec_data.get("raw_output_json", "{}"),
                error_message=exec_data.get("error_message")
            )
            db.add(agent_exec)

        # 2. Persist Triage Result
        triage_data = final_state.get("triage")
        if triage_data:
            triage_record = TriageResult(
                submission_id=submission.id,
                severity=triage_data["severity"],
                priority=triage_data["priority"],
                affected_component=triage_data["affected_component"],
                confidence=triage_data["confidence"],
                reasoning=triage_data["reasoning"],
                evidence_json=json.dumps(triage_data.get("evidence", [])),
                historical_mapping_json=json.dumps(triage_data.get("historical_mapping", {})),
                classification_source=triage_data.get("classification_source", "deterministic_expert")
            )
            db.add(triage_record)

        # 3. Persist Log Analysis Result
        log_data = final_state.get("log_analysis")
        if log_data:
            log_record = LogAnalysisResult(
                submission_id=submission.id,
                has_logs=log_data["has_logs"],
                status=log_data["status"],
                exception_type=log_data.get("exception_type"),
                error_message=log_data.get("error_message"),
                failure_point=log_data.get("failure_point"),
                file_name=log_data.get("file_name"),
                line_number=log_data.get("line_number"),
                chained_exceptions_json=json.dumps(log_data.get("chained_exceptions", [])),
                affected_code_path_json=json.dumps(log_data.get("affected_code_path", [])),
                technical_findings_json=json.dumps(log_data.get("technical_findings", [])),
                confidence=log_data.get("confidence", 0.0),
                analysis_source=log_data.get("analysis_source", "deterministic_parser")
            )
            db.add(log_record)

        # 4. Persist Historical Defect References
        matches = final_state.get("historical_matches", [])
        for match in matches:
            ref = HistoricalDefectReference(
                submission_id=submission.id,
                source_id=str(match["source_id"]),
                product=match.get("product"),
                component=match.get("component"),
                summary=match.get("summary", ""),
                similarity_score=match.get("similarity_score", 0.0),
                resolution=match.get("resolution"),
                severity=match.get("severity"),
                priority=match.get("priority"),
                is_duplicate=match.get("is_duplicate", False),
                issue_url=match.get("issue_url")
            )
            db.add(ref)

        # 5. Persist Final Consolidated Analysis Result
        rc = final_state.get("root_cause", {})
        rem = final_state.get("remediation", {})
        final_record = FinalAnalysisResult(
            submission_id=submission.id,
            root_cause_hypothesis=rc.get("hypothesis", ""),
            remediation_recommendations_json=json.dumps(rem.get("recommendations", [])),
            validation_steps_json=json.dumps(rem.get("validation_steps", [])),
            overall_confidence=rc.get("confidence", 0.80),
            full_result_json=json.dumps(final_state, default=str)
        )
        db.add(final_record)

        # Update submission status
        has_errors = bool(final_state.get("errors"))
        submission.status = "partial" if has_errors else "completed"

        # Sync with legacy Analysis table for backwards compatibility
        legacy_analysis = db.query(Analysis).filter(Analysis.id == submission.id).first()
        if not legacy_analysis:
            legacy_analysis = Analysis(id=submission.id, title=submission.title, project=submission.project, description=submission.description, logs=submission.raw_logs)
            db.add(legacy_analysis)
        legacy_analysis.status = submission.status
        legacy_analysis.severity = triage_data.get("severity") if triage_data else None
        legacy_analysis.category = triage_data.get("affected_component") if triage_data else None
        legacy_analysis.confidence = triage_data.get("confidence") if triage_data else None
        legacy_analysis.result_json = json.dumps(final_state, default=str)

        db.commit()
        return final_state

    except Exception as exc:
        logger.error(f"Workflow execution failure for submission #{submission.id}: {exc}")
        submission.status = "failed"
        db.commit()
        raise
