"""Unit tests for single-use node invite creation, GitHub agent join prompt, and secure join endpoint."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from unittest.mock import patch

from muse.nodes import (
    accept_node_invite,
    create_node_invite,
    list_node_invites,
    list_nodes,
    revoke_node_invite,
)
from muse.store import Store


class NodeInviteTests(unittest.TestCase):
    def test_invite_stores_only_hash_and_generates_agent_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp + "/data") as store:
                res = create_node_invite(
                    store, "客厅 Windows", "https://linze.dhmip.cn",
                    region="auto", capabilities=["chat", "gpu"], ttl_hours=24,
                )
                self.assertTrue(res["ok"])
                prompt = res["agent_prompt"]
                self.assertIn("https://github.com/13220103449/LinZe.git", prompt)
                self.assertIn("Python 3.10+", prompt)
                self.assertIn("-m muse worker", prompt)
                self.assertIn("install_node.sh", prompt)
                self.assertIn("install_node.ps1", prompt)
                self.assertIn("无需公网 IP", prompt)
                self.assertIn("device_id", prompt)
                self.assertNotIn("nohup python3 run.py", prompt)
                self.assertIn("客厅 Windows", prompt)
                self.assertIn("https://linze.dhmip.cn", prompt)
                self.assertIn("lz_join_", prompt)
                # Raw token must NOT be stored in DB
                m = re.search(r"lz_join_[A-Za-z0-9_-]+", prompt)
                self.assertIsNotNone(m)
                raw_tok = m.group(0)
                row = store._one("SELECT * FROM node_invites WHERE id=?", (res["invite"]["id"],))
                self.assertNotEqual(row["token_hash"], raw_tok)
                self.assertEqual(len(row["token_hash"]), 64)
                # list_node_invites never exposes token_hash
                listed = list_node_invites(store)
                self.assertNotIn("token_hash", listed[0])

    def test_single_use_join_replay_rejection_and_revoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp + "/data") as store:
                res = create_node_invite(store, "海外 VPS", "https://linze.dhmip.cn", region="overseas")
                raw_tok = re.search(r"lz_join_[A-Za-z0-9_-]+", res["agent_prompt"]).group(0)

                # Remote client trying to register loopback is rejected without burning invite
                code0, r0 = accept_node_invite(store, raw_tok, "http://127.0.0.1:8765", client_ip="203.0.113.5")
                self.assertEqual(code0, 400)

                # Valid join claims token and registers + probes node
                with patch("muse.nodes.probe_node", return_value={"id": 2, "name": "海外 VPS", "online": True, "latency_ms": 42, "last_error": ""}):
                    code1, r1 = accept_node_invite(
                        store, raw_tok, "http://203.0.113.9:8765",
                        region="overseas", capabilities=["chat", "overseas"], client_ip="203.0.113.9",
                    )
                self.assertEqual(code1, 200)
                self.assertTrue(r1["ok"])
                self.assertTrue(r1["online"])
                self.assertEqual(r1["name"], "海外 VPS")
                self.assertEqual(len(list_nodes(store)), 2)

                # Replay MUST be rejected
                code2, _ = accept_node_invite(store, raw_tok, "http://203.0.113.99:8765", client_ip="203.0.113.99")
                self.assertEqual(code2, 403)

                # Revoked invite cannot be used
                res2 = create_node_invite(store, "废弃机", "https://linze.dhmip.cn")
                raw_tok2 = re.search(r"lz_join_[A-Za-z0-9_-]+", res2["agent_prompt"]).group(0)
                self.assertTrue(revoke_node_invite(store, res2["invite"]["id"]))
                code3, _ = accept_node_invite(store, raw_tok2, "http://192.168.1.88:8765", client_ip="192.168.1.88")
                self.assertEqual(code3, 403)

                # Expired invite is rejected cleanly
                res3 = create_node_invite(store, "过期机", "https://linze.dhmip.cn")
                raw_tok3 = re.search(r"lz_join_[A-Za-z0-9_-]+", res3["agent_prompt"]).group(0)
                store._exec("UPDATE node_invites SET expires_at='2020-01-01T00:00:00' WHERE id=?", (res3["invite"]["id"],))
                code4, _ = accept_node_invite(store, raw_tok3, "http://192.168.1.89:8765", client_ip="192.168.1.89")
                self.assertEqual(code4, 403)


if __name__ == "__main__":
    unittest.main()
