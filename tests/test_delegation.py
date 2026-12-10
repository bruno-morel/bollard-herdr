import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_helpers import F


class DelegationPrompts(unittest.TestCase):
    def test_both_role_prompts_and_explicit_guided_turns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for role in ("studio", "work"):
                for herdr in (True, False):
                    with self.subTest(role=role, herdr=herdr), patch.dict(os.environ, {}, clear=True), patch.object(
                        F.A, "preferences", return_value=root / "role.agent"
                    ), patch.object(F.A, "packet", return_value=root):
                        if herdr:
                            os.environ["HC_TERMINAL_ID"] = "t1"
                        text = F.A.prompt(root, "example", role)
                        self.assertIn("use scoped child agents by default", text)
                        self.assertNotIn("unless the user explicitly asks", text)
                        self.assertIn(f"{role} flow helper example --from-lead" if herdr else "native child-agent tools", text)
                        self.assertIn("Do not implement application code" if role == "studio" else "HANDOFF PREPARATION", text)
            for fix in (True, False):
                text = F.task_prompt(dict(stream="example", token="abc", step=1), fix=fix)
                self.assertIn("work flow helper example --from-lead", text)
                self.assertNotIn("or start any other agents", text)
                self.assertIn("LAST operation", text)
