"""Runtime agent settings the pi agent can change by prompt.

Only keys that the running code actually reads are exposed; each one is
applied to the live object (config module / LLM engine), not just stored.
"""

import config

# section -> key -> (validator, applier). Validators raise ValueError.


def _int_range(lo, hi):
    def check(v):
        n = int(v)
        if not lo <= n <= hi:
            raise ValueError(f"must be between {lo} and {hi}")
        return n

    return check


def _set_llm_model(model_id):
    from modules.llm import get_llm_engine
    from modules.providers import groq_registry

    ids = {m["id"] for m in groq_registry.models()}
    if model_id not in ids:
        raise ValueError(f"unknown Groq model '{model_id}'")
    get_llm_engine().model = model_id


SETTINGS = {
    "llm": {"model": (str, _set_llm_model)},
    "rag": {
        "candidate_k": (
            _int_range(4, 100),
            lambda v: setattr(config, "RETRIEVAL_CANDIDATE_K", v),
        ),
        "max_chunks": (
            _int_range(1, 20),
            lambda v: setattr(config, "RAG_MAX_EVIDENCE_CHUNKS", v),
        ),
    },
    "web": {
        "results": (
            _int_range(1, 10),
            lambda v: setattr(config, "WEB_SEARCH_RESULTS", v),
        ),
    },
}


def get_config() -> dict:
    from modules.llm import get_llm_engine

    return {
        "llm": {"model": get_llm_engine().model},
        "rag": {
            "candidate_k": config.RETRIEVAL_CANDIDATE_K,
            "max_chunks": config.RAG_MAX_EVIDENCE_CHUNKS,
        },
        "web": {"results": config.WEB_SEARCH_RESULTS},
    }


def update_config(patch: dict) -> dict:
    """Validate the whole patch first, then apply. Raises ValueError."""
    staged = []
    for section, values in (patch or {}).items():
        if section not in SETTINGS or not isinstance(values, dict):
            raise ValueError(f"unknown section '{section}'")
        for key, value in values.items():
            if key not in SETTINGS[section]:
                raise ValueError(f"unknown setting '{section}.{key}'")
            check, apply = SETTINGS[section][key]
            try:
                staged.append((apply, check(value)))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{section}.{key}: {exc}") from exc
    for apply, value in staged:
        apply(value)
    return get_config()
