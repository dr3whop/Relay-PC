"""Inspect and patch the node map from a ComfyUI API-format workflow export."""

from copy import deepcopy
import re


_SAMPLER_FIELDS = ("seed", "steps", "cfg", "sampler_name", "scheduler")
_DIMENSION_FIELDS = ("width", "height")


def _node_inputs(workflow, class_type):
    return {
        node_id: node["inputs"]
        for node_id, node in workflow.items()
        if isinstance(node, dict)
        and node.get("class_type") == class_type
        and isinstance(node.get("inputs"), dict)
    }


def _conditioning_encoders(workflow, encoders, links):
    """Follow conditioning dependencies upstream, stopping at text encoders."""
    visited = set()
    found = set()
    while links:
        link = links.pop()
        if (not isinstance(link, list) or len(link) != 2
                or not isinstance(link[0], str) or type(link[1]) is not int):
            continue
        node_id = link[0]
        if node_id in visited:
            continue
        visited.add(node_id)
        if node_id in encoders:
            found.add(node_id)
            continue
        node = workflow.get(node_id)
        if isinstance(node, dict) and isinstance(node.get("inputs"), dict):
            links.extend(node["inputs"].values())
    return found


def inspect_workflow(workflow):
    """Return prompt roles, samplers and latent sizes keyed by JSON node ID.

    Sampler links take precedence over node titles. An encoder can appear in
    both roles when it feeds both. Encoders with no clear role are unclassified.
    Linked input values are returned in their original API format.
    """
    if not isinstance(workflow, dict):
        raise TypeError("workflow must be an API-format node dictionary")

    encoders = _node_inputs(workflow, "CLIPTextEncode")
    samplers = _node_inputs(workflow, "KSampler")
    latents = _node_inputs(workflow, "EmptyLatentImage")
    roles = {
        role: _conditioning_encoders(
            workflow, encoders, [inputs.get(role) for inputs in samplers.values()]
        )
        for role in ("positive", "negative")
    }
    prompts = {"positive": {}, "negative": {}, "unclassified": {}}
    for node_id, inputs in encoders.items():
        matches = [role for role, ids in roles.items() if node_id in ids]
        if not matches:
            metadata = workflow[node_id].get("_meta")
            title = metadata.get("title") if isinstance(metadata, dict) else None
            if isinstance(title, str):
                matches = re.findall(r"\b(?:positive|negative)\b", title.lower())
                matches = list(set(matches))
            if len(matches) != 1:
                matches = ["unclassified"]
        for role in matches:
            prompts[role][node_id] = inputs.get("text")

    return deepcopy({
        "prompts": prompts,
        "samplers": {
            node_id: {field: inputs[field] for field in _SAMPLER_FIELDS if field in inputs}
            for node_id, inputs in samplers.items()
        },
        "latent_images": {
            node_id: {field: inputs[field] for field in (*_DIMENSION_FIELDS, "batch_size") if field in inputs}
            for node_id, inputs in latents.items()
        },
    })


def patch_workflow(workflow, prompt=None, negative_prompt=None, seed=None,
                   steps=None, cfg=None, width=None, height=None):
    """Return a deep copy with overrides applied to matching literal inputs.

    None keeps a value and an empty string clears a prompt. Missing fields,
    linked inputs and unclassified prompts are left alone. A shared prompt
    can only be changed by passing the same text for both roles.
    """
    prompt_overrides = {"positive": prompt, "negative": negative_prompt}
    sampler_overrides = {"seed": seed, "steps": steps, "cfg": cfg}
    dimension_overrides = {"width": width, "height": height}

    for role, value in prompt_overrides.items():
        if value is not None and not isinstance(value, str):
            raise TypeError(f"{role} prompt must be a string")
    if seed is not None and (type(seed) is not int or not 0 <= seed < 2**64):
        raise ValueError("seed must be an unsigned 64-bit integer")
    for field, value in {"steps": steps, **dimension_overrides}.items():
        if value is not None and (type(value) is not int or value < 1):
            raise ValueError(f"{field} must be a positive integer")
    if cfg is not None and (type(cfg) not in (int, float) or not 0 <= cfg < float("inf")):
        raise ValueError("cfg must be a finite nonnegative number")

    summary = inspect_workflow(workflow)
    prompts = summary["prompts"]
    shared = prompts["positive"].keys() & prompts["negative"].keys()
    if prompt != negative_prompt and any(isinstance(prompts["positive"][node_id], str)
                                         for node_id in shared):
        raise ValueError("shared positive and negative encoders require the same prompt")

    patched = deepcopy(workflow)
    for role, value in prompt_overrides.items():
        if value is not None:
            for node_id, text in prompts[role].items():
                if isinstance(text, str):
                    patched[node_id]["inputs"]["text"] = value

    for group, overrides in (("samplers", sampler_overrides),
                             ("latent_images", dimension_overrides)):
        for node_id, fields in summary[group].items():
            for field, value in overrides.items():
                if value is not None and type(fields.get(field)) in (int, float):
                    patched[node_id]["inputs"][field] = value
    return patched


def format_workflow_summary(workflow):
    """Format discovered prompts, sampler settings and latent sizes as text."""
    summary = inspect_workflow(workflow)
    lines = []
    for role, nodes in summary["prompts"].items():
        for node_id, value in nodes.items():
            lines.append(f"{role.capitalize()} prompt [{node_id}] {value!r}")
    for group, label in (("samplers", "KSampler"), ("latent_images", "EmptyLatentImage")):
        for node_id, fields in summary[group].items():
            settings = ", ".join(f"{field}={value!r}" for field, value in fields.items())
            lines.append(f"{label} [{node_id}] {settings}".rstrip())
    return "\n".join(lines) or "No supported workflow nodes found."
