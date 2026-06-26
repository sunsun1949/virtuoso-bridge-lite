"""Tool definitions for sub-agents — Claude API format.

Each tool is a dict with ``name``, ``description``, and ``input_schema``
(JSON Schema).  Handler functions execute the tool against the live
VirtuosoClient, returning structured results.

Tools are grouped by agent type.  A tool may appear in multiple groups
when it serves overlapping needs.
"""

from __future__ import annotations

import json
from typing import Any

# ---------------------------------------------------------------------------
# Tool registry — name → handler
# ---------------------------------------------------------------------------

_registry: dict[str, Any] = {}


def register(name: str):
    """Decorator: register a handler function for tool *name*."""
    def dec(fn):
        _registry[name] = fn
        return fn
    return dec


def get_handler(name: str):
    """Look up a tool handler by name."""
    return _registry.get(name)


# ===================================================================
# Tool definitions (Claude API format)
# ===================================================================

# -- Plan Agent tools --------------------------------------------------

PLAN_TOOLS = [
    {
        "name": "get_current_design",
        "description": "Get the currently open cellview in Virtuoso. Returns library, cell, and view name.",
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "read_schematic",
        "description": "Read the full schematic topology: instances, pins, nets, and CDF parameters. Given a library and cell name. If omitted, reads the currently open schematic.",
        "input_schema": {
            "type": "object",
            "properties": {
                "lib": {"type": "string", "description": "Library name. Omit to use the currently open design."},
                "cell": {"type": "string", "description": "Cell name. Omit to use the currently open design."},
            },
        },
    },
    {
        "name": "list_libraries",
        "description": "List available design libraries in Virtuoso.",
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "get_cdf_params",
        "description": "Get CDF (Component Description Format) parameters for a specific instance in the schematic, e.g. transistor width/length/fingers.",
        "input_schema": {
            "type": "object",
            "properties": {
                "lib": {"type": "string", "description": "Library name."},
                "cell": {"type": "string", "description": "Cell name."},
                "instance_name": {"type": "string", "description": "Instance name in the schematic, e.g. 'M0' or 'I5'."},
            },
        },
    },
    {
        "name": "execute_skill",
        "description": "Execute an arbitrary SKILL expression in Virtuoso and return the result. Use for custom queries not covered by other tools.",
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "SKILL code to execute."},
            },
            "required": ["code"],
        },
    },
]

# -- Sim Agent tools ----------------------------------------------------

SIM_TOOLS = [
    {
        "name": "get_current_design",
        "description": "Get the currently open cellview in Virtuoso.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "open_maestro_session",
        "description": "Open a Maestro (ADE Assembler) session for a given library and cell.",
        "input_schema": {
            "type": "object",
            "properties": {
                "lib": {"type": "string", "description": "Library name."},
                "cell": {"type": "string", "description": "Cell name."},
            },
            "required": ["lib", "cell"],
        },
    },
    {
        "name": "execute_skill",
        "description": "Execute SKILL code in Virtuoso. Use for setting up analyses, configuring maestro, running simulations, checking results.",
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "SKILL code to execute."},
            },
            "required": ["code"],
        },
    },
    {
        "name": "take_screenshot",
        "description": "Take a screenshot of a Virtuoso window (CIW, schematic, or maestro).",
        "input_schema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Window target: 'ciw', 'current', 'schematic', 'maestro', or a window number.",
                    "default": "current",
                },
            },
        },
    },
]

# -- Check Agent tools --------------------------------------------------

CHECK_TOOLS = [
    {
        "name": "list_simulation_history",
        "description": "List recent simulation history entries for a maestro session. Each entry includes history name, timestamp, and status.",
        "input_schema": {
            "type": "object",
            "properties": {
                "lib": {"type": "string", "description": "Library name."},
                "cell": {"type": "string", "description": "Cell name."},
            },
            "required": ["lib", "cell"],
        },
    },
    {
        "name": "execute_skill",
        "description": "Execute SKILL code to query simulation results, extract metrics, or browse data.",
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "SKILL code to execute."},
            },
            "required": ["code"],
        },
    },
    {
        "name": "take_screenshot",
        "description": "Take a screenshot of a Virtuoso window to visualize waveforms, schematics, or results.",
        "input_schema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Window target.", "default": "current"},
            },
        },
    },
    {
        "name": "list_libraries",
        "description": "List all design libraries available in Virtuoso.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

# -- Knowledge Agent tools ----------------------------------------------

KNOWLEDGE_TOOLS = [
    {
        "name": "read_schematic",
        "description": "Read schematic topology to document circuit structure.",
        "input_schema": {
            "type": "object",
            "properties": {
                "lib": {"type": "string"},
                "cell": {"type": "string"},
            },
        },
    },
    {
        "name": "execute_skill",
        "description": "Execute SKILL to query simulation data, waveforms, or circuit properties.",
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "SKILL code."},
            },
            "required": ["code"],
        },
    },
    {
        "name": "take_screenshot",
        "description": "Capture a screenshot for inclusion in the report.",
        "input_schema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "default": "current"},
            },
        },
    },
    {
        "name": "write_markdown_file",
        "description": "Write a .md file to disk. Returns the file path.",
        "input_schema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "Filename, e.g. 'opamp_report.md'."},
                "content": {"type": "string", "description": "Full markdown content."},
            },
            "required": ["filename", "content"],
        },
    },
]

# Mapping: agent_type → tool definitions
AGENT_TOOLS = {
    "plan": PLAN_TOOLS,
    "sim": SIM_TOOLS,
    "check": CHECK_TOOLS,
    "knowledge": KNOWLEDGE_TOOLS,
}


# ===================================================================
# Tool handler implementations
# ===================================================================

# Import happens lazily to avoid circular imports and to allow the
# module to load without an active Virtuoso connection.


def _get_client() -> Any:
    """Create a VirtuosoClient from the current environment."""
    from virtuoso_bridge import VirtuosoClient
    return VirtuosoClient.from_env()


@register("get_current_design")
def handle_get_current_design(client=None, **kwargs) -> dict:
    """Get the currently open cellview."""
    c = client or _get_client()
    lib, cell, view = c.get_current_design()
    return {"lib": lib, "cell": cell, "view": view}


@register("read_schematic")
def handle_read_schematic(client=None, lib=None, cell=None, **kwargs) -> dict:
    """Read schematic topology."""
    from virtuoso_bridge.virtuoso.schematic.reader import read_schematic
    c = client or _get_client()

    if lib and cell:
        # Open the design first
        c.open_cell_view(lib, cell, view="schematic", mode="r")

    result = read_schematic(c, lib=lib, cell=cell, include_positions=True)
    # Truncate very large outputs for LLM context
    instances = result.get("instances", [])
    nets = result.get("nets", [])
    pins = result.get("pins", [])

    return {
        "instances": instances[:150],  # cap at 150 instances
        "instance_count": len(instances),
        "nets": nets[:100],
        "net_count": len(nets),
        "pins": pins,
        "truncated": len(instances) > 150 or len(nets) > 100,
    }


@register("list_libraries")
def handle_list_libraries(client=None, **kwargs) -> dict:
    """List available libraries."""
    c = client or _get_client()
    r = c.execute_skill(
        r"let((libs) libs = ddGetLibList() "
        r"  foreach(mapcan lib libs (list (list (ddGetObjName lib) ddGetObjReadPath lib)) lib))"
    )
    # Parse the SKILL output
    output = (r.output or "").strip()
    return {"libraries": output, "raw": output}


@register("get_cdf_params")
def handle_get_cdf_params(client=None, lib=None, cell=None, instance_name=None, **kwargs) -> dict:
    """Get CDF parameters for an instance."""
    c = client or _get_client()
    if not lib or not cell or not instance_name:
        return {"error": "lib, cell, and instance_name are required"}

    skill = (
        f'let((cv inst cdf) cv = dbOpenCellViewByType("{lib}" "{cell}" "schematic" "schematic" "r") '
        f'  inst = dbFindInstance(cv "{instance_name}") '
        f"  if(inst then cdf = inst~>cdfData~>parameters else nil) "
        f"  dbClose(cv) "
        f"  cdf)"
    )
    r = c.execute_skill(skill)
    return {"instance": instance_name, "cdf_params": (r.output or "").strip()}


@register("execute_skill")
def handle_execute_skill(client=None, code=None, **kwargs) -> dict:
    """Execute arbitrary SKILL code."""
    c = client or _get_client()
    r = c.execute_skill(code)
    return {
        "output": (r.output or "").strip(),
        "status": r.status.value if hasattr(r.status, 'value') else str(r.status),
        "errors": r.errors,
    }


@register("take_screenshot")
def handle_take_screenshot(client=None, target="current", **kwargs) -> dict:
    """Take a screenshot."""
    import tempfile
    import base64
    from pathlib import Path

    c = client or _get_client()
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = tmp.name

    try:
        resolved = target
        if target.isdigit():
            resolved = int(target)
        result = c.screenshot(output=tmp_path, target=resolved)
        if result.status.value == "success":
            data = Path(tmp_path).read_bytes()
            b64 = base64.b64encode(data).decode("ascii")
            return {"status": "success", "screenshot_base64": b64[:200] + "..." if len(b64) > 200 else b64}
        return {"status": "error", "errors": result.errors}
    finally:
        try:
            Path(tmp_path).unlink(missing_ok=True)
        except Exception:
            pass


@register("open_maestro_session")
def handle_open_maestro_session(client=None, lib=None, cell=None, **kwargs) -> dict:
    """Open a Maestro session."""
    c = client or _get_client()
    skill = (
        f'maeOpenSession( strcat( "{lib}" "/" "{cell}" "/maestro" ) ) '
        f'let((s) s = maeGetActiveSession() if(s maeGetSessionName(s) ""))'
    )
    r = c.execute_skill(skill)
    return {"session": (r.output or "").strip(), "status": "success" if r.ok else "failed"}


@register("list_simulation_history")
def handle_list_simulation_history(client=None, lib=None, cell=None, **kwargs) -> dict:
    """List simulation history entries."""
    c = client or _get_client()
    skill = (
        f'maeOpenSession( strcat( "{lib}" "/" "{cell}" "/maestro" ) ) '
        "let((s hist) s = maeGetActiveSession() "
        "  hist = maeGetHistoryList(s) "
        "  foreach(mapcan h hist (list (list maeGetHistoryName(h) maeGetHistoryStatus(h)))))"
    )
    r = c.execute_skill(skill)
    return {"histories": (r.output or "").strip()}


@register("write_markdown_file")
def handle_write_markdown_file(client=None, filename=None, content=None, **kwargs) -> dict:
    """Write a markdown file to disk."""
    from pathlib import Path
    from datetime import datetime

    if not filename or not content:
        return {"error": "filename and content are required"}

    # Default output directory: ./docs/
    output_dir = Path.cwd() / "docs"
    output_dir.mkdir(parents=True, exist_ok=True)
    filepath = output_dir / filename
    filepath.write_text(content, encoding="utf-8")

    return {"filepath": str(filepath), "size_bytes": len(content)}
