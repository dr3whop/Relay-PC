import unittest

from orchestrator import _coalesce_contract_checks
from webhook_bridge import chat_transport_fields


class SignedChatTransport(unittest.TestCase):
    def test_reads_unique_fields_verbatim_without_authenticating(self):
        signature = "sha256=" + "aB" * 32
        prompt = f"Verify this delivery. Timestamp: 1700000000. Signature: {signature}."
        self.assertEqual(chat_transport_fields(prompt),
                         {"timestamp": "1700000000", "signature": signature})
        self.assertEqual(chat_transport_fields(prompt + " Timestamp: 1700000001."), {})
        self.assertEqual(chat_transport_fields(prompt + f" Signature: {signature}."), {})
        self.assertEqual(chat_transport_fields("Timestamp: 1700000000. Signature: short."), {})


class SandboxContractChecks(unittest.TestCase):
    def test_coalesces_only_standalone_checks_covered_by_a_declared_chain(self):
        def check(capability, **arguments):
            return {"tool": "self_test_runner", "arguments": {"capability": capability, **arguments}}

        declared = check("folder_scan", downstream_tool="folder_plan")
        standalone = check("folder_plan")
        unrelated = check("validate_config")
        undeclared = check("validate_config", downstream_tool="folder_plan")
        steps = (standalone, declared, unrelated, undeclared)
        self.assertEqual(_coalesce_contract_checks(steps), (declared, unrelated, undeclared))
        self.assertEqual(_coalesce_contract_checks((undeclared, standalone)), (undeclared, standalone))
