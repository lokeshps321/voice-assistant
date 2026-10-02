"""Agent routing, connect flow and approvals (python -m unittest tests.test_agent_flow).

The pi sidecar is replaced by a fake so these run offline and fast; the
sidecar itself is covered by agent-runtime/test (npm test).
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import app as app_module
from modules import agent_routes, chats, mcp_connect


class FakeSidecar:
    def __init__(self):
        self.pending = None
        self.calls = []
        self.run_reply = {"text": "You have 2 meetings tomorrow.", "tools_used": ["mcp_google-calendar_list_events"]}
        self.servers = []
        self.down = False

    async def get(self, path, timeout=5):
        self.calls.append(("GET", path))
        if self.down:
            raise ConnectionError("All connection attempts failed")
        if path.startswith("/pending"):
            return {"pending": self.pending}
        if path == "/config":
            return {"mcp": {"servers": self.servers}}
        return {"status": "ok"}

    async def post(self, path, body, timeout=None):
        self.calls.append(("POST", path, body))
        if self.down:
            raise ConnectionError("All connection attempts failed")
        if path == "/confirm":
            was, self.pending = self.pending, None
            if not was:
                return {"status": "none", "text": "There is nothing waiting for approval."}
            if body["approve"]:
                return {"status": "done", "text": "Done - the meeting is on your calendar.",
                        "tool": "google-calendar/create_event"}
            return {"status": "cancelled", "text": "Okay, cancelled. Nothing was changed."}
        if path == "/run":
            return dict(self.run_reply)
        return {}


class AgentFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "chats").mkdir()
        self.registry = self.tmp / "mcp.json"
        self.registry.write_text(json.dumps({"servers": []}))
        self.env = self.tmp / ".env"
        self.env.write_text("GROQ_API_KEY=x\n")
        self.sidecar = FakeSidecar()
        patches = [
            mock.patch.object(mcp_connect, "REGISTRY_FILE", self.registry),
            mock.patch.object(mcp_connect, "PENDING_FILE", self.tmp / "state" / "pending.json"),
            mock.patch.object(mcp_connect, "ENV_FILE", self.env),
            mock.patch.object(chats, "_store", chats.ChatStore(self.tmp / "chats")),
            mock.patch.object(agent_routes, "_sidecar_get", self.sidecar.get),
            mock.patch.object(agent_routes, "_sidecar_post", self.sidecar.post),
            mock.patch.dict("os.environ", {}, clear=False),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        for name in ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GITHUB_PAT"):
            mock.patch.dict("os.environ", {name: ""}).start()
        self.addCleanup(mock.patch.stopall)
        self.client = TestClient(app_module.app)

    def chat(self, message, chat_id=None):
        data = {"message": message, "use_rag": "false", "use_web": "false"}
        if chat_id:
            data["chat_id"] = chat_id
        resp = self.client.post("/chat", data=data)
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()

    def install(self, name):
        reg = {"servers": [{"name": name, "transport": "http", "url": "https://x/mcp"}]}
        self.registry.write_text(json.dumps(reg))

    # ---------------------------------------------------------- detection

    def test_detects_connect_requests_with_typos(self):
        self.assertEqual(mcp_connect.detect_service("connect my google calender"), "google-calendar")
        self.assertEqual(mcp_connect.detect_service("please connect to Notion"), "notion")
        self.assertEqual(mcp_connect.detect_service("connect https://mcp.acme.dev/mcp"), "https://mcp.acme.dev/mcp")
        self.assertIsNone(mcp_connect.detect_service("add a meeting with Ravi tomorrow at 4pm"))

    def test_does_not_hijack_general_questions(self):
        svc = mcp_connect.detect_service("how do I connect to wifi on ubuntu 22")
        self.assertFalse(agent_routes._is_connect_command("how do I connect to wifi on ubuntu 22", svc))

    def test_yes_no_replies(self):
        for t in ("yes", "Yes!", "go ahead", "haan", "ok"):
            self.assertEqual(mcp_connect.reply_kind(t), "yes", t)
        for t in ("no", "cancel", "nahi"):
            self.assertEqual(mcp_connect.reply_kind(t), "no", t)
        self.assertIsNone(mcp_connect.reply_kind("yes and also what is the waterfall model"))

    def test_only_connected_services_route_to_agent(self):
        self.assertFalse(mcp_connect.wants_agent("what meetings do I have tomorrow"))
        self.install("google-calendar")
        self.assertTrue(mcp_connect.wants_agent("what meetings do I have tomorrow"))
        self.assertFalse(mcp_connect.wants_agent("explain the waterfall model"))

    # ------------------------------------------------------------ connect

    def test_google_without_keys_shows_setup_and_key_boxes(self):
        out = self.chat("connect google calendar")
        self.assertTrue(out["agent"])
        self.assertIn("/connect/callback", out["response"])
        self.assertEqual(out["display"]["secrets"]["names"],
                         ["GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET"])
        self.assertEqual(json.loads(self.registry.read_text())["servers"], [])

    def test_connect_returns_login_link(self):
        with mock.patch.object(mcp_connect, "_reload",
                               return_value=[{"name": "notion", "status": "needs_auth",
                                              "authUrl": "https://mcp.notion.com/authorize?x=1"}]):
            out = self.chat("connect notion")
        self.assertEqual(out["display"]["connect"]["url"], "https://mcp.notion.com/authorize?x=1")
        self.assertIn("notion", [s["name"] for s in json.loads(self.registry.read_text())["servers"]])

    def test_failed_connect_rolls_back(self):
        with mock.patch.object(mcp_connect, "_reload",
                               return_value=[{"name": "linear", "status": "down", "error": "boom"}]):
            out = self.chat("connect linear")
        self.assertIn("Could not connect", out["response"])
        self.assertEqual(json.loads(self.registry.read_text())["servers"], [])

    def test_local_package_needs_yes_first(self):
        out = self.chat("connect playwright")
        self.assertIn("runs a program on this computer", out["response"])
        self.assertEqual(json.loads(self.registry.read_text())["servers"], [])
        with mock.patch.object(mcp_connect, "_reload",
                               return_value=[{"name": "playwright", "status": "up", "tools": ["a", "b"]}]):
            out = self.chat("yes", out["chat_id"])
        self.assertIn("is connected", out["response"])

    def test_disconnect_needs_yes(self):
        self.install("notion")
        out = self.chat("disconnect notion")
        self.assertIn("Disconnect **notion**", out["response"])
        out = self.chat("no", out["chat_id"])
        self.assertIn("cancelled", out["response"])
        self.assertEqual(len(json.loads(self.registry.read_text())["servers"]), 1)

    # ---------------------------------------------------------- approvals

    def test_agent_write_asks_then_yes_runs(self):
        self.install("google-calendar")
        self.sidecar.run_reply = {
            "text": "Done! I created it.",  # model claims success - must be ignored
            "tools_used": ["mcp_google-calendar_create_event"],
            "confirmation": {"id": "abc", "summary": "google-calendar -> create_event\n- summary: Meeting with Ravi"},
        }
        out = self.chat("add a meeting with Ravi tomorrow at 4pm to my calendar")
        self.assertIn("Shall I go ahead", out["response"])
        self.assertNotIn("Done!", out["response"])
        self.assertEqual(out["display"]["confirm"]["id"], "abc")

        self.sidecar.pending = {"id": "abc", "summary": "..."}
        out2 = self.chat("yes", out["chat_id"])
        self.assertIn("on your calendar", out2["response"])
        self.assertIn(("POST", "/confirm", {"chat_id": out["chat_id"], "approve": True}), self.sidecar.calls)

    def test_no_cancels_pending_action(self):
        self.sidecar.pending = {"id": "abc", "summary": "..."}
        store = chats.get_chat_store()
        chat = store.create()
        out = self.chat("no", chat["id"])
        self.assertIn("cancelled", out["response"])

    def test_sidecar_down_falls_back_to_normal_chat(self):
        self.install("google-calendar")
        self.sidecar.down = True
        fake_llm = mock.MagicMock()

        async def resolve(*a, **k):
            return {"ambiguous": False, "resolved_query": "what meetings do I have"}

        async def chat_async(*a, **k):
            return {"format": "text", "text": "normal answer", "table": None, "chart": None}

        fake_llm.resolve_query_async = resolve
        fake_llm.chat_async = chat_async
        with mock.patch.object(app_module, "get_llm_engine", return_value=fake_llm):
            out = self.chat("what meetings do I have tomorrow")
        self.assertEqual(out["response"], "normal answer")
        self.assertNotIn("agent", out)

    # ------------------------------------------------------------- secrets

    def test_secrets_only_accept_connector_keys(self):
        ok = self.client.post("/secrets", data={"name": "GOOGLE_OAUTH_CLIENT_ID", "value": "abc.apps"})
        self.assertEqual(ok.status_code, 200)
        self.assertNotIn("abc.apps", ok.text)
        self.assertIn("GOOGLE_OAUTH_CLIENT_ID=abc.apps", self.env.read_text())
        self.assertIn("GROQ_API_KEY=x", self.env.read_text())
        bad = self.client.post("/secrets", data={"name": "GROQ_API_KEY", "value": "steal"})
        self.assertEqual(bad.status_code, 400)
        self.assertNotIn("steal", self.env.read_text())


if __name__ == "__main__":
    unittest.main()
