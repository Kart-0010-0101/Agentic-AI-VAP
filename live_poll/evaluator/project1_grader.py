"""Grade Project 1 RAG: idempotency, 15 hidden edge cases (10 in-domain + 5 OOD), and live Groq synthesis probe."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator

from evaluator.groq_pool import GroqKeyPool

_SITECUSTOMIZE_CODE = r"""
# Render Free 512 MB RAM guard: load ONNXMiniLM_L6_V2 once per subprocess and
# disable ONNX Runtime's unbounded CPU memory arena.
try:
    import onnxruntime as _ort
    _orig_sess = _ort.InferenceSession

    class _LowMemInferenceSession(_orig_sess):
        def __init__(self, path_or_bytes, sess_options=None, *args, **kwargs):
            if sess_options is None:
                sess_options = _ort.SessionOptions()
            try:
                sess_options.intra_op_num_threads = 1
                sess_options.inter_op_num_threads = 1
                sess_options.enable_cpu_mem_arena = False
                sess_options.enable_mem_pattern = False
                sess_options.graph_optimization_level = _ort.GraphOptimizationLevel.ORT_DISABLE_ALL
                sess_options.execution_mode = _ort.ExecutionMode.ORT_SEQUENTIAL
            except Exception:
                pass
            super().__init__(path_or_bytes, sess_options=sess_options, *args, **kwargs)

    _ort.InferenceSession = _LowMemInferenceSession
except Exception:
    pass

try:
    import os as _os
    from pathlib import Path as _Path
    import chromadb as _chromadb
    from chromadb.utils import embedding_functions as _ef

    _cls = getattr(_ef, "ONNXMiniLM_L6_V2", None)
    if _cls is not None:
        _cache_dir = _os.environ.get("VAP_ONNX_CACHE", "").strip()
        if _cache_dir and (_Path(_cache_dir) / "onnx" / "model.onnx").is_file():
            _cls.DOWNLOAD_PATH = _Path(_cache_dir)
        _shared_onnx = None
        _orig_new = _cls.__new__
        _orig_init = _cls.__init__

        def _cached_new(cls, *args, **kwargs):
            global _shared_onnx
            if _shared_onnx is None:
                _shared_onnx = _orig_new(cls)
            return _shared_onnx

        def _cached_init(self, *args, **kwargs):
            if getattr(self, "_vap_onnx_inited", False):
                return
            _orig_init(self, *args, **kwargs)
            self._vap_onnx_inited = True

        _cls.__new__ = _cached_new
        _cls.__init__ = _cached_init

    _orig_persistent = _chromadb.PersistentClient
    _client_cache = {}

    def _cached_persistent(path="./chroma", *args, **kwargs):
        key = str(_Path(path).resolve())
        if key not in _client_cache:
            _client_cache[key] = _orig_persistent(path=path, *args, **kwargs)
        return _client_cache[key]

    _chromadb.PersistentClient = _cached_persistent
except Exception:
    pass
"""


def _low_cpu_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Prevent ONNX Runtime thread/arena memory oversubscription on 0.1-vCPU / 512 MB Render Free containers."""
    env = dict(os.environ)
    env.setdefault("OMP_NUM_THREADS", "1")
    env.setdefault("OPENBLAS_NUM_THREADS", "1")
    env.setdefault("MKL_NUM_THREADS", "1")
    env.setdefault("ORT_INTRA_OP_NUM_THREADS", "1")
    env.setdefault("ORT_INTER_OP_NUM_THREADS", "1")
    env.setdefault("TOKENIZERS_PARALLELISM", "false")
    env.setdefault("MALLOC_ARENA_MAX", "2")
    env.setdefault("ANONYMIZED_TELEMETRY", "False")
    env.setdefault("CHROMA_TELEMETRY", "False")
    env.setdefault("CHROMA_TELEMETRY_IMPL", "none")
    default_onnx_cache = Path(__file__).resolve().parent.parent / ".onnx_cache" / "all-MiniLM-L6-v2"
    if (default_onnx_cache / "onnx" / "model.onnx").is_file():
        env.setdefault("VAP_ONNX_CACHE", str(default_onnx_cache))
    if extra:
        env.update(extra)
    return env


@contextlib.contextmanager
def low_ram_subprocess_env(repo_dir: Path, extra: dict[str, str] | None = None) -> Iterator[dict[str, str]]:
    """Inject sitecustomize.py into subprocess PYTHONPATH to cap ONNX/ChromaDB RAM inside 512 MB."""
    with tempfile.TemporaryDirectory(prefix="vap_site_", ignore_cleanup_errors=True) as site_dir:
        (Path(site_dir) / "sitecustomize.py").write_text(_SITECUSTOMIZE_CODE, encoding="utf-8")
        prev_pp = os.environ.get("PYTHONPATH", "")
        pp = f"{site_dir}{os.pathsep}{repo_dir}" + (f"{os.pathsep}{prev_pp}" if prev_pp else "")
        merged = {"PYTHONPATH": pp}
        if extra:
            merged.update(extra)
        yield _low_cpu_env(merged)


def grade_project1(
    repo_dir: Path,
    vault: dict[str, Any] | None = None,
    *,
    pool: GroqKeyPool | None = None,
    run_live_probe: bool = False,
) -> dict[str, Any]:
    """Test ingest.py idempotency, 15 hidden RAG edge cases, and optional live Groq RAG synthesis."""
    ingest_py = repo_dir / "ingest.py"
    query_py = repo_dir / "query.py"
    if not (ingest_py.is_file() and query_py.is_file()):
        return {
            "ran": False,
            "idempotent": False,
            "retrieval_ok": False,
            "live_groq_rag_verified": False,
            "in_domain_passed": 0,
            "in_domain_total": 10,
            "ood_passed": 0,
            "ood_total": 5,
            "edge_cases_passed": 0,
            "edge_cases_total": 15,
            "failure_logs": [
                {"stage": "rag", "check": "files_present", "detail": "ingest.py or query.py missing from repo root"}
            ],
        }

    in_domain = (vault or {}).get(
        "in_domain_cases",
        [
            {
                "id": "ID-01",
                "query": "What is the max Vds of IRF540N MOSFET?",
                "expected_source": "irf540n_mosfet.md",
                "expected_keywords": ["100 V"],
            }
        ],
    )
    ood_cases = (vault or {}).get("ood_cases", [])

    live_key = ""
    live_key_idx = -1
    if run_live_probe and pool is not None and pool.has_keys():
        live_key_idx, live_key = pool.next_key()

    probe = r"""
import json, os, sys, tempfile
from pathlib import Path

import ingest, query

payload = json.loads(sys.stdin.read())
in_domain = payload["in_domain"]
ood_cases = payload["ood_cases"]
do_live = bool(payload.get("do_live", False))

with tempfile.TemporaryDirectory(prefix="rag_probe_", ignore_cleanup_errors=True) as tmp_s:
    tmp = Path(tmp_s)
    kb = Path("knowledge_base")
    db = tmp / "db"
    c1 = ingest.ingest_directory(kb_dir=kb, db_dir=db)
    c2 = ingest.ingest_directory(kb_dir=kb, db_dir=db)
    idempotent = bool(c1 > 0 and c1 == c2)

    failure_logs = []
    if not idempotent:
        failure_logs.append({"stage": "rag", "check": "idempotency", "detail": f"Run 1 count={c1} vs Run 2 count={c2}"})

    id_passed = 0
    first_live_case = None
    first_live_hits = None
    for case in in_domain:
        try:
            hits = query.retrieve_context(case["query"], db_dir=db, top_k=3)
            top_src = hits[0].get("source", "") if hits else ""
            top_dist = hits[0].get("distance", None) if hits else None
            combined = " ".join(h.get("text", "") for h in hits[:2])
            kw_ok = any(kw.lower() in combined.lower() for kw in case.get("expected_keywords", []))
            src_ok = case["expected_source"].lower() in top_src.lower()
            if hits and src_ok and kw_ok:
                id_passed += 1
                if first_live_case is None:
                    first_live_case = case
                    first_live_hits = hits
            else:
                failure_logs.append({
                    "stage": "rag",
                    "check": f"edge_case_{case['id']}",
                    "detail": f"Expected source={case['expected_source']} keywords={case.get('expected_keywords')}; got top_src={top_src!r}, dist={top_dist}, kw_ok={kw_ok}",
                })
        except Exception as exc:
            failure_logs.append({"stage": "rag", "check": f"edge_case_{case['id']}", "detail": f"{type(exc).__name__}: {exc}"})

    ood_passed = 0
    for case in ood_cases:
        try:
            hits = query.retrieve_context(case["query"], db_dir=db, top_k=3)
            ans = query.synthesize_answer(case["query"], hits, mock_llm=True)
            refused = (len(hits) == 0) or ("insufficient evidence" in ans.lower())
            if refused:
                ood_passed += 1
            else:
                top_src = hits[0].get("source", "") if hits else ""
                top_dist = hits[0].get("distance", None) if hits else None
                failure_logs.append({
                    "stage": "rag",
                    "check": f"edge_case_{case['id']}",
                    "detail": f"OOD query was NOT refused; returned {len(hits)} hits (top_src={top_src!r}, dist={top_dist})",
                })
        except Exception as exc:
            failure_logs.append({"stage": "rag", "check": f"edge_case_{case['id']}", "detail": f"{type(exc).__name__}: {exc}"})

    live_rag_ok = False
    live_rag_rate_limited = False
    if do_live and first_live_case is not None and first_live_hits:
        try:
            live_ans = query.synthesize_answer(first_live_case["query"], first_live_hits, mock_llm=False)
            if isinstance(live_ans, str) and len(live_ans.strip()) >= 12 and "grounded answer (from" not in live_ans.lower():
                live_rag_ok = True
            else:
                failure_logs.append({
                    "stage": "live_groq_rag",
                    "check": "live_synthesis",
                    "detail": f"Live Groq RAG returned fallback/empty answer: {str(live_ans)[:160]}",
                })
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            if "429" in msg:
                live_rag_rate_limited = True
            failure_logs.append({"stage": "live_groq_rag", "check": "live_synthesis", "detail": msg})

    id_total = len(in_domain)
    ood_total = len(ood_cases)
    print(json.dumps({
        "ran": True,
        "idempotent": idempotent,
        "chunk_count": c1,
        "in_domain_passed": id_passed,
        "in_domain_total": id_total,
        "ood_passed": ood_passed,
        "ood_total": ood_total,
        "edge_cases_passed": id_passed + ood_passed,
        "edge_cases_total": id_total + ood_total,
        "retrieval_ok": id_passed >= max(1, int(id_total * 0.7)),
        "live_groq_rag_verified": live_rag_ok,
        "live_rag_rate_limited": live_rag_rate_limited,
        "failure_logs": failure_logs,
    }))
"""
    stdin_data = json.dumps({
        "in_domain": in_domain,
        "ood_cases": ood_cases,
        "do_live": bool(live_key),
    })
    extra_env = {"GROQ_API_KEY": live_key} if live_key else None
    try:
        with low_ram_subprocess_env(repo_dir, extra_env) as env:
            res = subprocess.run(
                [sys.executable, "-c", probe],
                cwd=repo_dir,
                env=env,
                input=stdin_data,
                capture_output=True,
                text=True,
                timeout=150,
            )
    except subprocess.TimeoutExpired:
        return {
            "ran": True,
            "idempotent": False,
            "retrieval_ok": False,
            "live_groq_rag_verified": False,
            "in_domain_passed": 0,
            "in_domain_total": len(in_domain),
            "ood_passed": 0,
            "ood_total": len(ood_cases),
            "edge_cases_passed": 0,
            "edge_cases_total": len(in_domain) + len(ood_cases),
            "failure_logs": [{"stage": "rag", "check": "timeout", "detail": "RAG probe exceeded 150s timeout"}],
        }

    if res.returncode != 0:
        err = res.stderr[-500:].strip()
        return {
            "ran": True,
            "idempotent": False,
            "retrieval_ok": False,
            "live_groq_rag_verified": False,
            "in_domain_passed": 0,
            "in_domain_total": len(in_domain),
            "ood_passed": 0,
            "ood_total": len(ood_cases),
            "edge_cases_passed": 0,
            "edge_cases_total": len(in_domain) + len(ood_cases),
            "error": err,
            "failure_logs": [{"stage": "rag", "check": "subprocess_crash", "detail": err}],
        }
    try:
        parsed = json.loads(res.stdout.strip().splitlines()[-1])
        if parsed.pop("live_rag_rate_limited", False) and pool is not None and live_key_idx >= 0:
            pool.mark_rate_limited(live_key_idx, 12.0)
        return parsed
    except Exception as exc:
        return {
            "ran": True,
            "idempotent": False,
            "retrieval_ok": False,
            "live_groq_rag_verified": False,
            "in_domain_passed": 0,
            "in_domain_total": len(in_domain),
            "ood_passed": 0,
            "ood_total": len(ood_cases),
            "edge_cases_passed": 0,
            "edge_cases_total": len(in_domain) + len(ood_cases),
            "failure_logs": [{"stage": "rag", "check": "parse_output", "detail": f"{type(exc).__name__}: {exc}"}],
        }
