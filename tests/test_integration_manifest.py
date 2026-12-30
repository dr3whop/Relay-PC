"""Approved provider manifests contain data and bounded schemas only."""
import copy
import json
from unittest import TestCase

import integration_manifest as manifest


class ManifestTests(TestCase):
    def test_templates_roundtrip_and_hash_field_order_independently(self):
        for name in ("temperature","bambu-status","home-status","mcp_stdio","mcp_streamable_http"):
            with self.subTest(name=name):
                model=manifest.template(name)
                parsed=manifest.parse(json.dumps(model))
                self.assertEqual(parsed,model)
                self.assertEqual(manifest.digest(parsed),manifest.digest(dict(reversed(list(model.items())))))

    def test_manifest_cannot_attach_scripts_addresses_credentials_or_unknown_protocols(self):
        for fields in ({"command":"example"},{"url":"http://public.example.test"},
                       {"token":"sample"},{"protocol":"shell"},{"zone":"internet"},{"version":True},
                       {"description":"api_key=not-a-real-secret"},{"adapter":"custom-python"}):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                manifest.validate(manifest.template("mcp_stdio")|fields)
        with self.assertRaises(ValueError):
            manifest.parse('{"id":"first","id":"second"}')
        with self.assertRaises(ValueError):
            manifest.parse('{"version":Infinity}')

    def test_schema_rejects_remote_refs_unbounded_types_effect_drift_and_bad_fixtures(self):
        original=manifest.template("mcp_streamable_http")
        for field,schema in (
            ("input",{"type":"object","properties":{},"required":[],"additionalProperties":True}),
            ("input",{"type":"object","properties":{},"required":[],"additionalProperties":False,"$ref":"https://example.test"}),
            ("result",{"type":"object","properties":{"token":{"type":"string","maxLength":120}},"additionalProperties":False}),
            ("result",{"type":"object","properties":{"celsius":{"type":"number"}},"additionalProperties":False}),
        ):
            working=copy.deepcopy(original)
            working["tools"][0][field]=schema
            with self.subTest(field=field,schema=schema),self.assertRaises(ValueError):
                manifest.validate(working)
        for result in ({"celsius":float("nan")},{"celsius":True},{"celsius":"21.5"},{"celsius":500},
                       {"celsius":22,"untrusted":"ignored"}):
            with self.subTest(result=result):
                self.assertFalse(manifest.value_matches(original["tools"][0]["result"],result))
        old=copy.deepcopy(original)
        old["tools"][0]["effect"]="external_action"
        with self.assertRaises(ValueError):
            manifest.validate(old)
        self.assertNotEqual(manifest.digest(old),manifest.digest(original))

    def test_fixed_rest_routes_and_descriptions_do_not_accept_replacement_tools(self):
        model=manifest.template("temperature")
        model["tools"][0]["id"]="delete"
        with self.assertRaises(ValueError):
            manifest.validate(model)
        model=manifest.template("mcp_stdio")
        model["tools"].append(copy.deepcopy(model["tools"][0]))
        with self.assertRaises(ValueError):
            manifest.validate(model)
