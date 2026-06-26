"""Structured output JSON Schemas for each sub-agent.

Each sub-agent must return results conforming to its schema so the
Master Agent can reliably parse, display, and forward the data.
"""

# ---------------------------------------------------------------------------
# Plan Agent — simulation planning
# ---------------------------------------------------------------------------

PLAN_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "circuit_summary": {
            "type": "string",
            "description": "Brief description of the circuit topology, function, and key devices identified."
        },
        "tests": {
            "type": "array",
            "description": "Ordered list of simulation tests to perform.",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Short test name, e.g. 'DC Operating Point' or 'AC Analysis'."},
                    "analysis": {
                        "type": "string",
                        "enum": ["dc", "ac", "tran", "pss", "pnoise", "sp", "stb", "noise", "xf", "custom"],
                        "description": "Spectre analysis type."
                    },
                    "description": {"type": "string", "description": "What this test measures and why it's needed."},
                    "parameters": {
                        "type": "object",
                        "description": "Analysis parameters (frequency ranges, sweep variables, temperature, etc.).",
                        "additionalProperties": True,
                    },
                    "expected_results": {
                        "type": "array",
                        "description": "Key metrics expected from this test, e.g. ['gain > 60dB', 'PM > 45°'].",
                        "items": {"type": "string"},
                    },
                    "priority": {
                        "type": "string",
                        "enum": ["critical", "important", "optional"],
                        "description": "How essential this test is."
                    },
                },
                "required": ["name", "analysis", "description", "priority"],
            },
        },
        "dependencies": {
            "type": "object",
            "description": "Any prerequisites — models, PDK, sub-circuits — needed before simulation.",
            "properties": {
                "models_needed": {"type": "array", "items": {"type": "string"}},
                "subcircuits_needed": {"type": "array", "items": {"type": "string"}},
                "pdk_requirements": {"type": "string"},
            },
        },
        "notes": {"type": "string", "description": "Additional notes or caveats for the simulation engineer."},
    },
    "required": ["circuit_summary", "tests"],
}


# ---------------------------------------------------------------------------
# Sim Agent — simulation execution
# ---------------------------------------------------------------------------

SIM_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "overall_status": {
            "type": "string",
            "enum": ["completed", "partial", "failed"],
            "description": "Overall execution status across all tests."
        },
        "results": {
            "type": "array",
            "description": "Per-test execution results.",
            "items": {
                "type": "object",
                "properties": {
                    "test_name": {"type": "string"},
                    "status": {"type": "string", "enum": ["success", "failed", "timeout", "skipped"]},
                    "elapsed_seconds": {"type": "number"},
                    "metrics": {
                        "type": "object",
                        "description": "Key extracted metrics (gain, BW, PM, noise, power, etc.).",
                        "additionalProperties": True,
                    },
                    "artifacts": {
                        "type": "array",
                        "description": "Paths to output files (PSF, netlist, logs, screenshots).",
                        "items": {"type": "string"},
                    },
                    "error_message": {"type": "string", "description": "Error details if status is failed."},
                    "warnings": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["test_name", "status"],
            },
        },
        "summary": {"type": "string", "description": "Concise summary of all simulation results."},
    },
    "required": ["overall_status", "results", "summary"],
}


# ---------------------------------------------------------------------------
# Check Agent — result review & historical comparison
# ---------------------------------------------------------------------------

CHECK_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "current_results": {
            "type": "object",
            "description": "Summary of the latest simulation results under review.",
            "properties": {
                "test_count": {"type": "integer"},
                "passed": {"type": "integer"},
                "failed": {"type": "integer"},
                "key_metrics": {"type": "object", "additionalProperties": True},
            },
        },
        "comparisons": {
            "type": "array",
            "description": "Side-by-side comparisons with historical runs.",
            "items": {
                "type": "object",
                "properties": {
                    "metric": {"type": "string"},
                    "current_value": {"type": "string"},
                    "historical_value": {"type": "string"},
                    "historical_source": {"type": "string"},
                    "delta": {"type": "string"},
                    "assessment": {"type": "string", "enum": ["improved", "degraded", "similar", "new"]},
                },
            },
        },
        "anomalies": {
            "type": "array",
            "description": "Unexpected results, outliers, or potential issues flagged.",
            "items": {
                "type": "object",
                "properties": {
                    "test_name": {"type": "string"},
                    "description": {"type": "string"},
                    "severity": {"type": "string", "enum": ["critical", "warning", "info"]},
                },
            },
        },
        "recommendations": {"type": "string"},
    },
    "required": ["current_results"],
}


# ---------------------------------------------------------------------------
# Knowledge Agent — documentation & knowledge extraction
# ---------------------------------------------------------------------------

KNOWLEDGE_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "report_path": {"type": "string", "description": "Path to the generated .md report file."},
        "sections": {
            "type": "array",
            "description": "Sections included in the report.",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "content_summary": {"type": "string"},
                },
            },
        },
        "extracted_knowledge": {
            "type": "array",
            "description": "Key design insights extracted, suitable for a knowledge base.",
            "items": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "insight": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                },
            },
        },
        "figures": {
            "type": "array",
            "description": "Paths to generated figures (screenshots, plots).",
            "items": {"type": "string"},
        },
        "circuit_parameters": {
            "type": "object",
            "description": "Extracted circuit design parameters (device sizes, bias points, etc.).",
            "additionalProperties": True,
        },
    },
    "required": ["report_path", "sections"],
}


# Mapping from agent type to output schema
AGENT_SCHEMAS = {
    "plan": PLAN_OUTPUT_SCHEMA,
    "sim": SIM_OUTPUT_SCHEMA,
    "check": CHECK_OUTPUT_SCHEMA,
    "knowledge": KNOWLEDGE_OUTPUT_SCHEMA,
}
