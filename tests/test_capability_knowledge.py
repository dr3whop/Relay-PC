"""Check the deployed catalog and bundled help from Check.cmd."""

import ast
import re
from pathlib import Path
from unittest import TestCase

from capability_registry import (DEVELOPER_CHAT_TOOLS, DISCOVERABLE_TOOLS, DOMAIN_SUB_ACTIONS, TOOLS,
                                 _ACTION_INPUTS, _INPUTS, build_capability_manifest)
from checked_planning import select_tools
from relay_commands import CAPABILITY_GUIDE, CAPABILITY_REFERENCE, _HELP_GUIDES, _guide_sections


ROOT = Path(__file__).resolve().parents[1]
FIELDS = {"purpose", "parameters", "output", "scope", "downstream"}
MATCHING_NAMES = re.compile(r"keyword|utterance|trigger|(?:example|match)_?phrase", re.I)


class CapabilityKnowledgeTests(TestCase):
    def test_registered_contracts_match_bundled_help(self):
        self.assertIn(CAPABILITY_GUIDE, _HELP_GUIDES)
        guide = (ROOT / CAPABILITY_GUIDE).read_text(encoding="utf-8")
        reference = guide.split(f"## {CAPABILITY_REFERENCE}\n", 1)[1].split("\n## ", 1)[0]
        rows = re.findall(r"^\| `([^`]+)` \| (.+) \| (.+) \|$", reference, re.M)
        self.assertCountEqual([name for name, _, _ in rows], DISCOVERABLE_TOOLS)
        bundled = "\n".join(section.text for section in _guide_sections(
            ROOT, CAPABILITY_GUIDE, _HELP_GUIDES[CAPABILITY_GUIDE]))
        quick_start = (ROOT / "START_HERE.html").read_text(encoding="utf-8")
        self.assertIn(f'href="{CAPABILITY_GUIDE}#personal-auto-capability-reference"', quick_start)
        manifest = build_capability_manifest()
        for name, description, links in rows:
            with self.subTest(capability=name):
                entry = TOOLS[name]
                self.assertEqual(set(entry), FIELDS)
                for field in ("purpose", "output", "scope"):
                    self.assertIsInstance(entry[field], str)
                    self.assertTrue(entry[field].strip(), field)
                schema = entry["parameters"]
                self.assertEqual(schema["type"], "object")
                self.assertIs(schema["additionalProperties"], False)
                self.assertIsInstance(schema["properties"], dict)
                for parameter in schema["properties"].values():
                    self.assertIn(parameter["type"], {"boolean", "integer", "number", "object", "string", "array"})
                    self.assertTrue(parameter["description"].strip())
                self.assertIsInstance(entry["downstream"], tuple)
                self.assertEqual(len(entry["downstream"]), len(set(entry["downstream"])))
                self.assertTrue(set(entry["downstream"]) <= TOOLS.keys() - {name})
                self.assertEqual(description, f"{entry['output']} {entry['scope']}")
                self.assertEqual(links, ", ".join(entry["downstream"]) or "—")
                self.assertIn(f"| `{name}` | {description} | {links} |", bundled)
                self.assertIn(f"Output: {entry['output']} Scope: {entry['scope']}", manifest)

        for domain, actions in DOMAIN_SUB_ACTIONS.items():
            for operation in actions.values():
                self.assertNotIn("\n"+operation+":", manifest)
                entry = TOOLS[operation]
                self.assertIn(f"Output: {entry['output']} Scope: {entry['scope']}", manifest)
        for name in DEVELOPER_CHAT_TOOLS:
            self.assertNotIn("\n"+name+":", manifest)

        contracts = list(_INPUTS.items())
        contracts.extend((name, groups) for (name, _), groups in _ACTION_INPUTS.items())
        for name, groups in contracts:
            fields = set(TOOLS[name]["parameters"]["properties"])
            if name == "print_bed_packer":
                # The bed packer takes the turn's entire attachment list.
                fields.add("file")
            for group in groups:
                with self.subTest(capability=name, required=group):
                    self.assertTrue(group)
                    self.assertTrue(set(group) <= fields)

    def test_catalog_declarations_are_structured_metadata(self):
        tree = ast.parse((ROOT / "capability_registry.py").read_text(encoding="utf-8"))
        catalog = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id == "TOOLS" for target in node.targets))
        self.assertIsInstance(catalog, ast.Dict)
        self.assertCountEqual([ast.literal_eval(key) for key in catalog.keys], TOOLS.keys())
        definitions = {target.id: node.value for node in tree.body if isinstance(node, ast.Assign)
                       for target in node.targets if isinstance(target, ast.Name)}
        for key, declaration in zip(catalog.keys, catalog.values):
            with self.subTest(capability=key.value):
                self.assertIsInstance(declaration, ast.Call)
                self.assertEqual(declaration.func.id, "_tool")
                self.assertEqual(len(declaration.args), 1)
                self.assertIsInstance(ast.literal_eval(declaration.args[0]), str)
                for keyword in declaration.keywords:
                    self.assertIsNotNone(keyword.arg)
                    self.assertNotRegex(keyword.arg, MATCHING_NAMES)
                    value = keyword.value
                    if keyword.arg in {"output", "scope"}:
                        self.assertIsInstance(ast.literal_eval(value), str)
                    elif keyword.arg == "downstream":
                        self.assertIsInstance(ast.literal_eval(value), tuple)
                    else:
                        if isinstance(value, ast.Name):
                            value = definitions[value.id]
                        parameter = ast.literal_eval(value)
                        self.assertIsInstance(parameter, tuple)
                        self.assertEqual(len(parameter), 2)
                        self.assertTrue(all(isinstance(item, str) for item in parameter))

        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                self.assertNotRegex(node.id, MATCHING_NAMES)
        shortlist = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                         and node.name == "shortlist")
        literals = {node.value for line in shortlist.body[1:] for node in ast.walk(line)
                    if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        self.assertEqual(literals, {"\n", "purpose"})

    def test_review_routes_an_independent_two_step_request(self):
        def classify(rules, inputs, schema):
            self.assertIn("check_filament", rules)
            self.assertEqual(inputs["request"], prompt)
            self.assertEqual(inputs["available"], ["bambu_print_studio"])
            self.assertEqual(schema["json_schema"]["name"], "relay_route")
            return ('{"t":"chain","s":[{"t":"bambu_print_studio","a":{"action":"inspect","sub_action":"estimate_print"}},'
                    '{"t":"bambu_print_studio","a":{"sub_action":"check_filament","ams_slot":2}}]}')

        prompt = "Figure out what the attached job will consume, then compare it with the roll in bay two."
        plan, continued = select_tools(prompt, "3MF slicer package", classify, route_pass=2,
                                       names=("bambu_print_studio", "maker", "filament_tracker"))
        self.assertEqual(plan, ({"tool": "bambu_print_studio", "arguments": {"action":"inspect","sub_action":"estimate_print"}},
                                {"tool": "bambu_print_studio",
                                 "arguments": {"sub_action":"check_filament", "ams_slot": 2}}))
        self.assertFalse(continued)

    def test_domain_alias_preserves_conflicting_action_for_validation(self):
        scoped = ("bambu_print_studio",)
        result = select_tools("Estimate the sliced print.", "",
                              lambda *_: '{"t":"bambu_print_studio","a":{"action":"open","sub_action":"estimate_print"}}',
                              route_pass=1,names=scoped)
        self.assertIsNone(result)
