#!/usr/bin/env python3
"""Exercise installed HCOM through temporary MCP sessions. No provider or PTY."""
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import select
import subprocess as sp
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"bin"))
import repo_hcom as H


@contextmanager
def session(stream, role, helper=None):
    command = [sys.executable, "-I", str(H.HERE), str(stream), role]
    if helper:
        command.append(helper)
    # A parent environment must never enable approvals or join another directory.
    env = dict(os.environ, HCOM_DIR=str(stream.parent/"poison"), HCOM_AUTO_APPROVE="true",
               HCOM_AUTO_TRUST_WORKSPACE="true", HCOM_RELAY_ENABLED="true")
    with sp.Popen(command, env=env, text=True, stdin=sp.PIPE, stdout=sp.PIPE) as proc:
        def request(method, params):
            print(json.dumps({"id": 1, "jsonrpc": "2.0", "method": method, "params": params}),
                  file=proc.stdin, flush=True)
            assert select.select([proc.stdout], [], [], 12)[0], "messaging timeout"
            line = proc.stdout.readline()
            assert line, "messaging process exited early"
            return json.loads(line)["result"]

        def call(name, expect_error=False, **args):
            result = request("tools/call", {"name": name, "arguments": args})
            assert result.get("isError", False) == expect_error, result
            if not expect_error:
                return json.loads(result["content"][0]["text"])

        try:
            request("initialize", {"protocolVersion": "2025-06-18"})
            assert {t["name"] for t in request("tools/list", {})["tools"]} == {"peers","inbox","send_note"}
            yield call
        finally:
            proc.stdin.close()
            try:
                assert proc.wait(timeout=7) == 0
            except sp.TimeoutExpired:
                proc.kill()
                raise


def main():
    assert H.binary().is_file(), "Install the verified optional binary first"
    with tempfile.TemporaryDirectory(prefix="bollard-hcom-fixtures-") as tmp:
        agents = Path(tmp).resolve()/"state/repo-tools/agents"
        first = agents/("a"*16)/"feature-same"
        other = first.parent/"feature-other"
        different_repo = agents/("b"*16)/first.name
        for path in (first, other, different_repo):
            path.mkdir(parents=True)
        with ExitStack() as stack:
            work = stack.enter_context(session(first, "work"))
            studio = stack.enter_context(session(first, "studio"))
            outsider = stack.enter_context(session(other, "studio"))
            unrelated = stack.enter_context(session(different_repo, "studio"))
            assert outsider("peers")["peers"] == unrelated("peers")["peers"] == []
            outsider("send_note", peer="work", text="wrong stream", expect_error=True)
            with session(first, "work", "helper-0123456789") as helper:
                name = helper("peers")["name"]
                assert helper("peers")["peers"] == ["work"]
                assert set(work("peers")["peers"]) == {name, "studio"}
                assert studio("peers")["peers"] == ["work"]
                helper("send_note", peer="studio", text="wrong lead", expect_error=True)
                studio("send_note", peer=name, text="wrong helper", expect_error=True)
                helper("send_note", peer="work", text="helper report")
                assert work("peers")["unread"] == 1
            assert work("inbox") == [{"from": name, "text": "helper report"}]
            assert work("peers")["peers"] == ["studio"]
            work("send_note", peer="studio", text="one note — @work is text")
            assert studio("inbox") == [{"from": "work", "text": "one note — @work is text"}]
            studio("send_note", peer="work", text="ack")
            assert outsider("inbox") == unrelated("inbox") == []
            work("send_note", peer="all", text="broadcast", expect_error=True)
            work("send_note", peer="studio", text="body", sender="work", expect_error=True)
            work("kill", expect_error=True)
            for path in (first, other, different_repo):
                box = H.Mailbox(path, "studio")
                state = json.loads(box.run("config", "--json"))
                assert all(state.get(k) == v for k, v in H.SETTINGS.items())
                assert not (path.parent/"poison").exists()
        with session(first, "work") as resumed:
            assert resumed("inbox") == [{"from": "studio", "text": "ack"}]
            assert resumed("inbox") == []
        assert json.loads(H.Mailbox(first, "work").run("list", "--json")) == []
    print("PASS: real HCOM, separate repositories and streams, directed delivery, helper boundaries, "
          "resume, disconnect, approval/trust/relay off. No real agent launched.")


if __name__ == "__main__":
    main()
