"""Live steering while specialists run (``MMUAgent._run_listening``).

A message the person sends mid-turn is queued by the engine (``push_steering``). The
interactive strategist runs each tool batch on a worker thread and, while it waits,
answers any steer with one short side reply streamed on the ``steer`` channel. The reply
opens with a decision line: ``continue`` lets the specialists finish, ``recall`` stops
only the delegation tree (the turn continues) so the strategist can replan. The steer
and reply are recorded before the strategist's next call. Eval profiles never listen.

These tests drive ``_flush_parallel_batch`` directly with a fake gateway, a blocking
fake ``delegate_task`` that reads the gateway's cancel event when it starts (exactly as
real specialists do), and a scripted side-reply LLM.
"""

import threading
import time

from thoughtflow import MEMORY, TOOL

from hotfix_harness.conversation.turns import visible_messages
from hotfix_harness.llm_factory import TurnCancelled
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.mmu_agent import (
    STEER_REPLY_FALLBACK,
    MMUAgent,
    build_steer_instruction,
    split_steer_decision,
)


class FakeGateway:
    """The slice of ``AdmissionGateway`` that live steering touches."""

    running_summary = AdmissionGateway.running_summary

    def __init__(self, cancel_event):
        self.cancel_event = cancel_event
        self.completed_runs = []
        self.running_runs = {}
        self._lock = threading.Lock()


class SideReplyLLM:
    """Scripted side-reply model: streams ``reply`` as text deltas, or runs ``on_call``."""

    model = "fake-model"

    def __init__(self, reply, on_call=None):
        self.reply = reply
        self.on_call = on_call
        self.calls = []

    def chat(self, messages, tools=None, params=None, stream=False, cancel=None, **kwargs):
        self.calls.append({"messages": messages, "params": params, "seen_at": time.monotonic()})
        if self.on_call is not None:
            self.on_call()
        message = {"role": "assistant", "content": self.reply, "tool_calls": [], "finish_reason": "stop"}
        if not stream:
            return message

        def _events():
            for piece in self.reply.split(" "):
                yield {"type": "text_delta", "delta": piece + " "}
            yield {"type": "done", "message": message}

        return _events()


def _rig(reply, interactive=True, on_call=None):
    """Build an agent, its fake gateway, a blocking delegate, and the shared event log.

    The delegate registers a ``scout`` run, then waits until ``release`` is set or the
    cancel event it captured at start is set (returning ``"cancelled"``).
    """
    turn_cancel = threading.Event()
    gateway = FakeGateway(turn_cancel)
    events = []
    steers = []
    release = threading.Event()
    started = threading.Event()
    state = {"thread": None, "captured_cancel": None, "running": False}

    def _delegate(assignments=None, **_kwargs):
        state["thread"] = threading.get_ident()
        captured = gateway.cancel_event
        state["captured_cancel"] = captured
        with gateway._lock:
            gateway.running_runs["r001_h1_scout"] = {
                "role": "scout",
                "objective": "Map retry paths in runner.py",
                "started": time.monotonic(),
            }
        state["running"] = True
        started.set()
        try:
            while not release.is_set():
                if captured is not None and captured.is_set():
                    return "cancelled"
                time.sleep(0.02)
            return "scout verdict: found 2 retry paths"
        finally:
            state["running"] = False
            with gateway._lock:
                gateway.running_runs.pop("r001_h1_scout", None)

    tool = TOOL(
        name="delegate_task",
        description="Dispatch specialists.",
        parameters={"type": "object", "properties": {"assignments": {"type": "array"}}},
        fn=_delegate,
    )

    def _emit(event):
        logged = dict(event)
        logged["delegate_running"] = state["running"]
        events.append(logged)

    llm = SideReplyLLM(reply, on_call=on_call)
    if interactive:
        role_spec = {"role": "strategist", "hop": 0, "interactive": True}
        config = {"profile": "interactive"}
    else:
        role_spec = {"role": "strategist", "hop": 0, "interactive": False}
        config = {"eval_mode": True}
    agent = MMUAgent(
        llm=llm,
        tools=[tool],
        role_spec=role_spec,
        config=config,
        agent_id="strategist_hop0",
        emit_event=_emit,
        cancel_event=turn_cancel,
        stream_events=True,
        drain_steering_fn=lambda: [steers.pop(0) for _ in range(len(steers))],
        gateway=gateway,
    )
    memory = MEMORY()
    memory.add_msg("user", "Fix the retry test")
    memory.add_msg(
        "assistant",
        "",
        tool_calls=[{"id": "c1", "type": "function", "function": {"name": "delegate_task", "arguments": "{}"}}],
    )
    agent._active_memory = memory
    agent.last_wire_frame = {
        "messages": [{"role": "system", "content": "zone 1"}, {"role": "user", "content": "Fix the retry test"}],
        "tools": [tool.to_schema()],
        "params": {"max_tokens": 32768},
    }
    return {
        "agent": agent,
        "gateway": gateway,
        "memory": memory,
        "events": events,
        "steers": steers,
        "release": release,
        "started": started,
        "state": state,
        "llm": llm,
        "turn_cancel": turn_cancel,
    }


def _run_batch_in_background(rig):
    """Run the one-call delegate batch on a thread; return the thread and an outcome box."""
    box = {}

    def _go():
        try:
            rig["agent"]._flush_parallel_batch(
                rig["memory"],
                [{"call_id": "c1", "name": "delegate_task", "arguments": {"assignments": []}}],
                {"tool_calls": 0},
            )
        except BaseException as exc:
            box["error"] = exc

    runner = threading.Thread(target=_go, daemon=True)
    runner.start()
    return runner, box


def _wait_for(predicate, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def _of_type(events, kind):
    return [e for e in events if e.get("type") == kind]

import unittest


class LiveSteeringTests(unittest.TestCase):
    """Live steering while specialists run, without a Textual pilot."""

    def test_side_reply_streams_while_specialists_run_and_continue_lets_them_finish(self):
        rig = _rig("DECISION: continue\nNoted, runner.py stays untouched; the scout keeps mapping.")
        runner, box = _run_batch_in_background(rig)
        assert rig["started"].wait(5)
        rig["steers"].append("leave runner.py alone")

        assert _wait_for(lambda: _of_type(rig["events"], "hotfix_steer_reply"))
        reply_event = _of_type(rig["events"], "hotfix_steer_reply")[0]
        # Answered while the specialist is still working.
        assert reply_event["delegate_running"] is True
        assert reply_event["decision"] == "continue"
        assert reply_event["text"] == "Noted, runner.py stays untouched; the scout keeps mapping."
        applied = _of_type(rig["events"], "steering_applied")
        assert [e["text"] for e in applied] == ["leave runner.py alone"]
        streamed = "".join(e["delta"] for e in _of_type(rig["events"], "message_update") if e.get("channel") == "steer")
        assert "DECISION" not in streamed
        assert "runner.py stays untouched" in streamed
        assert not [e for e in _of_type(rig["events"], "message_update") if e.get("channel") == "text"]

        # The side frame is wire-valid: last prompt, the tool turn with a still-running result, the steer.
        sent = rig["llm"].calls[0]["messages"]
        assert sent[0]["content"] == "zone 1"
        assert sent[-3]["tool_calls"][0]["id"] == "c1"
        assert sent[-2]["role"] == "tool" and sent[-2]["tool_call_id"] == "c1"
        assert sent[-2]["content"].startswith("[still running]") and "scout: Map retry paths" in sent[-2]["content"]
        assert sent[-1]["role"] == "user" and "leave runner.py alone" in sent[-1]["content"]
        assert rig["llm"].calls[0]["params"]["max_tokens"] <= 2048

        rig["release"].set()
        runner.join(5)
        assert "error" not in box
        history = rig["memory"].get_llm_msgs(format="openai")
        assert history[-1]["role"] == "tool"
        assert history[-1]["content"] == "scout verdict: found 2 retry paths"

        # The exchange is recorded right before the next call, after the tool result.
        next_call = [{"role": "user", "content": "compiled frame"}]
        rig["agent"]._drain_steering_into(next_call)
        assert next_call[-1]["role"] == "user"
        assert 'The person said: "leave runner.py alone"' in next_call[-1]["content"]
        assert "has now reported back" in next_call[-1]["content"]
        history = rig["memory"].get_llm_msgs(format="openai")
        assert history[-2]["role"] == "tool" and history[-1]["role"] == "user"
        # A control record: not a restored person message, so Undo's turn count is unchanged.
        assert [m["content"] for m in visible_messages(rig["memory"]) if m["role"] == "user"] == ["Fix the retry test"]
        assert rig["gateway"].cancel_event is rig["turn_cancel"]

    def test_recall_stops_only_the_specialists_and_the_turn_continues(self):
        rig = _rig("DECISION: recall\nUnderstood - stopping the scout so I can replan without runner.py.")
        runner, box = _run_batch_in_background(rig)
        assert rig["started"].wait(5)
        rig["steers"].append("wrong file, stop and look at retry.py instead")

        runner.join(5)
        assert not runner.is_alive()
        assert "error" not in box
        # The specialist saw the delegation-scoped cancel, the turn's own event never fired.
        assert rig["state"]["captured_cancel"] is not rig["turn_cancel"]
        assert rig["state"]["captured_cancel"].is_set()
        assert not rig["turn_cancel"].is_set()
        assert rig["gateway"].cancel_event is rig["turn_cancel"]

        result = rig["memory"].get_llm_msgs(format="openai")[-1]
        assert result["role"] == "tool"
        assert result["content"].startswith("[Recalled]")
        assert "scout (Map retry paths in runner.py)" in result["content"]
        lanes = [e for e in _of_type(rig["events"], "hotfix_delegation_node") if e.get("status") == "recalled"]
        assert [e["run_id"] for e in lanes] == ["r001_h1_scout"]

        next_call = []
        rig["agent"]._drain_steering_into(next_call)
        assert "You recalled the running specialists" in next_call[-1]["content"]

    def test_decision_line_parsing_defaults_to_continue(self):
        assert split_steer_decision("DECISION: recall\nStopping now.") == ("recall", "Stopping now.")
        assert split_steer_decision("decision: Continue - fine\nKeep going.") == ("continue", "Keep going.")
        assert split_steer_decision("Sure, I will adjust.") == ("continue", "Sure, I will adjust.")
        assert split_steer_decision("DECISION: maybe\nHmm.") == ("continue", "DECISION: maybe\nHmm.")
        assert "recall" not in build_steer_instruction(["x"], can_recall=False)
        assert "DECISION: recall" in build_steer_instruction(["x"], can_recall=True)

    def test_unparseable_or_failed_side_reply_continues_and_keeps_the_steer(self):
        def _boom():
            raise RuntimeError("provider down")

        rig = _rig("unused", on_call=_boom)
        runner, box = _run_batch_in_background(rig)
        assert rig["started"].wait(5)
        rig["steers"].append("also add a test")
        assert _wait_for(lambda: _of_type(rig["events"], "hotfix_steer_reply"))
        reply_event = _of_type(rig["events"], "hotfix_steer_reply")[0]
        assert reply_event["decision"] == "continue"
        assert reply_event["text"] == STEER_REPLY_FALLBACK
        assert rig["state"]["running"] is True
        rig["release"].set()
        runner.join(5)
        assert "error" not in box
        next_call = []
        rig["agent"]._drain_steering_into(next_call)
        assert 'The person said: "also add a test"' in next_call[-1]["content"]

    def test_eval_profile_never_listens_and_runs_tools_inline(self):
        rig = _rig("DECISION: recall\nNo.", interactive=False)
        rig["release"].set()
        rig["steers"].append("ignored in eval")
        agent = rig["agent"]
        assert agent.listens_for_steering() is False
        agent._flush_parallel_batch(
            rig["memory"],
            [{"call_id": "c1", "name": "delegate_task", "arguments": {"assignments": []}}],
            {"tool_calls": 0},
        )
        assert rig["state"]["thread"] == threading.get_ident()
        assert rig["state"]["captured_cancel"] is rig["turn_cancel"]
        assert rig["steers"] == ["ignored in eval"]
        assert not rig["llm"].calls
        assert not _of_type(rig["events"], "hotfix_steer_reply")

    def test_stop_during_side_reply_aborts_the_turn_and_unwinds_specialists(self):
        holder = {}

        def _stop_mid_reply():
            holder["rig"]["turn_cancel"].set()
            raise TurnCancelled("stopped mid side reply")

        rig = _rig("unused", on_call=_stop_mid_reply)
        holder["rig"] = rig
        runner, box = _run_batch_in_background(rig)
        assert rig["started"].wait(5)
        rig["steers"].append("never mind")
        runner.join(5)
        assert not runner.is_alive()
        assert isinstance(box.get("error"), TurnCancelled)
        assert rig["state"]["captured_cancel"].is_set()
        assert rig["state"]["running"] is False
        assert rig["gateway"].cancel_event is rig["turn_cancel"]

    def test_steers_drained_together_get_one_reply(self):
        rig = _rig("DECISION: continue\nBoth noted.")
        runner, box = _run_batch_in_background(rig)
        assert rig["started"].wait(5)
        rig["steers"].extend(["first", "second"])
        assert _wait_for(lambda: _of_type(rig["events"], "hotfix_steer_reply"))
        rig["release"].set()
        runner.join(5)
        replies = _of_type(rig["events"], "hotfix_steer_reply")
        assert [event["steers"] for event in replies] == [["first", "second"]]


if __name__ == "__main__":
    unittest.main()
