"""Local ACP over stdio. Translation history belongs to one document only."""
from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

from .agent_client import HIDDEN, RULES, agent_environment, cli_workspace, failure, launcher, terminate_tree
from .clients import ServiceError
from .llm import ContextTooLong
from . import __version__


class RpcPipe:
    def __init__(self, argv, cwd, cancelled, *, read_only_dsh=False):
        self.cancelled = cancelled
        self.events = queue.Queue()
        self.sequence = 0
        env = agent_environment()
        if read_only_dsh:
            env["DSH_PERMISSION_MODE"] = "read-only"
        self.proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=HIDDEN,
                                     start_new_session=os.name != "nt")
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                self.events.put(line)
        finally:
            self.events.put(None)

    def send(self, **message):
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False) + "\n").encode())
        self.proc.stdin.flush()

    def call(self, method, params, deadline, *, update=None):
        self.sequence += 1
        self.send(method=method, id=self.sequence, params=params)
        while True:
            if self.cancelled():
                raise ServiceError("Agent 调用已取消。")
            if time.monotonic() >= deadline:
                raise ServiceError("Agent 响应超时，本次任务已停止。")
            try:
                line = self.events.get(timeout=0.25)
            except queue.Empty:
                continue
            if line is None:
                raise ServiceError("Agent 已断开，请检查登录、权限及 CLI 版本。")
            obj = json.loads(line)
            if "method" in obj:
                if "id" in obj:
                    if obj["method"] == "session/request_permission":
                        self.send(id=obj["id"], result={"outcome": {"outcome": "cancelled"}})
                    else:
                        self.send(id=obj["id"], error={"code": -32601, "message": "Unavailable"})
                    raise ServiceError("Agent 请求了额外操作，已拒绝并停止。")
                if update and obj["method"] == "session/update":
                    update(obj["params"])
            elif obj.get("id") == self.sequence:
                if obj.get("error"):
                    failure(obj["error"].get("code"), str(obj["error"]))
                return obj["result"]

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            terminate_tree(self.proc)
        self.reader.join(timeout=2)
        self.proc.stdout.close()


def initialize_acp(pipe, deadline):
    result = pipe.call("initialize", {"protocolVersion": 1, "clientCapabilities": {},
                       "clientInfo": {"name": "PaperSail", "version": __version__}}, deadline)
    if result.get("protocolVersion") != 1:
        raise ServiceError("Agent 不支持所需的 ACP 协议。")


class AcpSession:
    usage_reported = False

    def __init__(self, spec, timeout, *, translation=False, sources=None):
        self.spec, self.timeout = spec, timeout
        self.cancelled = lambda: False
        self.stack = ExitStack()
        self.pipe = None
        self.servers = []
        self.translation = translation
        self.sources = sources
        self.shared = translation or sources is not None
        self._reference = None
        self._session = None
        self._previous_id = None
        self.requests_sent = 0
        self._last_answer = ""
        self._room = None

    def close(self):
        self._session = None
        self._reference = None
        self._last_answer = ""
        self.stack.close()

    def start(self, deadline):
        self.cwd = self.stack.enter_context(cli_workspace(self.spec))
        dsh = self.spec.key == "dsh"
        argv = launcher(self.spec)
        if dsh:
            argv += ["--profile", "acp"]
        else:
            argv += ["acp", "serve", "--permission-mode", "default", "-C", self.cwd]
            if self.spec.model:
                argv.extend(["--model", self.spec.model])
            if self.spec.effort:
                argv.extend(["--effort", self.spec.effort])
        # Doubao sets its task workspace via -C. Its shared service can hold the launch directory.
        cwd = self.cwd if dsh else Path(self.spec.path).parent
        self.pipe = RpcPipe(argv, cwd, self.cancelled, read_only_dsh=dsh)
        self.stack.callback(self.pipe.close)
        initialize_acp(self.pipe, deadline)

    def new_session(self, deadline):
        if not self.pipe:
            self.start(deadline)
        session = self.pipe.call("session/new", {"cwd": self.cwd, "mcpServers": self.servers}, deadline)
        if self.spec.key == "dsh":
            if self.spec.model:
                option = next(x for x in session["configOptions"] if x["id"] == "model")
                choices = {key: value for key, _, value in dsh_models(option)}
                if self.spec.model not in choices:
                    raise ServiceError("所选 DeepSeek Harness 模型已不可用，请重新获取模型。")
                self.set_option(session, "model", choices[self.spec.model], deadline)
            if self.spec.effort:
                self.set_option(session, "reasoning_effort", self.spec.effort, deadline)
        return session

    def set_option(self, session, name, value, deadline):
        """ACP returns an updated option catalog. A model switch may change supported efforts."""
        option = next((x for x in session["configOptions"] if x["id"] == name), None)
        if not option or (name == "reasoning_effort" and value not in {o["value"] for o in option["options"]}):
            raise ServiceError("该会话不支持所选模型或推理强度，请刷新模型。")
        if option["currentValue"] != value:
            config = self.pipe.call("session/set_config_option", {
                "sessionId": session["sessionId"], "configId": name, "value": value}, deadline)
            session["configOptions"] = config["configOptions"]
            actual = {x["id"]: x.get("currentValue") for x in session["configOptions"]}
            if actual.get(name) != value:
                raise ServiceError("DeepSeek Harness 未应用所选模型或推理强度，已停止。")

    def renew(self):
        if self._session is not None:
            self._previous_id = self._session["sessionId"]
        self._session = None
        self._room = None
        self._last_answer = ""
        if self.sources:
            self._reference = self.sources.open()

    def chat(self, system, user, *, reading=None):
        deadline = time.monotonic() + self.timeout
        if self.shared and reading:
            raise ServiceError("精读与复核必须使用独立会话。")
        if not self.shared:
            return self._turn(system, user, deadline, reading)
        if self.translation:
            system = ("This is a new batch of the same paper. Return only this batch's requested format. "
                      "IDs, numbered tags and placeholders apply to this batch only. "
                      "In each paragraph preserve every numbered tag such as <b1> or </b2> "
                      "exactly as supplied, including its count. Never repeat a formula marker "
                      "when explaining its meaning.\n" + system)
        full = self._room is not None and self._room <= 0
        if self._session and full:
            self.renew()
        previous = self._session
        try:
            answer = self._turn(system, user, deadline, self._reference)
        except ContextTooLong:
            if previous is None:
                raise
            # Only a rejected turn can be sent again. Never continue a partial answer.
            self.renew()
            answer = self._turn(system, user, deadline, self._reference)
        self._last_answer = answer[0]
        return answer

    def _turn(self, system, user, deadline, reading):
        try:
            if reading and self._session is None:
                if not self.pipe:
                    self.start(deadline)
                if self.spec.key == "doubao":
                    reading.stage(self.cwd)
                elif not self.servers:
                    from .agent_paper_mcp import serve_paper
                    url = self.stack.enter_context(serve_paper(reading))
                    self.servers = [{"type": "http", "name": "papersail", "url": url, "headers": []}]
            session = self._session
            if session is None:
                session = self.new_session(deadline)
                if not session["sessionId"] or session["sessionId"] == self._previous_id:
                    raise ServiceError("Agent 未创建独立的新会话，已停止。")
                self._last_answer = ""
            if reading:
                reading.session_id = session["sessionId"]
            options = {x["id"]: x.get("currentValue") for x in session["configOptions"]}
            if self.spec.key == "dsh":
                if self.spec.effort and options.get("reasoning_effort") != self.spec.effort:
                    raise ServiceError("DeepSeek Harness 推理强度未生效，已停止。")
                if self.spec.model and ":".join(json.loads(options["model"])) != self.spec.model:
                    raise ServiceError("DeepSeek Harness 模型切换未生效，已停止。")
            elif options.get("_permissions") != "ask_always":
                raise ServiceError("豆包未启用始终确认权限，已停止。")
            elif ((self.spec.model and options.get("model") != self.spec.model)
                    or (self.spec.effort and options.get("effort") != self.spec.effort)):
                raise ServiceError("豆包实际模型或推理强度与设置不一致，已停止。")
            chunks = []

            def update(params):
                if params["sessionId"] != session["sessionId"]:
                    return
                event = params["update"]
                if event["sessionUpdate"] in ("tool_call", "tool_call_update"):
                    if self.servers:
                        if event.get("status") == "failed" or event.get("kind") in ("execute", "edit", "delete", "move", "fetch"):
                            raise ServiceError("文件精读调用了非预期工具或读取失败。")
                        return
                    if reading:
                        reading.update(event)
                        return
                    raise ServiceError("Agent 请求使用工具，已拒收结果。")
                if self.shared and event["sessionUpdate"] == "usage_update" and int(event["size"]) > 0:
                    self._room = int(event["size"]) - int(event["used"])
                if (reading or self.shared) and event["sessionUpdate"] == "config_option_update":
                    for option in event["configOptions"]:
                        if option["id"] in options and option.get("currentValue") != options[option["id"]]:
                            raise ServiceError("Agent 在处理期间更换了会话设置，已停止。")
                if event["sessionUpdate"] == "agent_message_chunk" and event["content"]["type"] == "text":
                    chunks.append(event["content"]["text"])

            rules = reading.paper.instructions(mcp=bool(self.servers)) if reading else RULES
            self.requests_sent += 1
            result = self.pipe.call("session/prompt", {"sessionId": session["sessionId"], "prompt": [
                {"type": "text", "text": rules + system + "\n\n" + user}]}, deadline, update=update)
            text = "".join(chunks).strip()
            if result.get("stopReason") != "end_turn" or not text:
                raise ServiceError("Agent 没有完整返回结果。")
            if self.translation:
                structured = "## Here is the input:" in user or "expert multilingual terminologist" in user
                if self.spec.key == "doubao" and structured:
                    # A service notice appended outside the JSON is not a paragraph.
                    text = text.removesuffix("> 本回答由AI生成，仅供参考，请仔细甄别，谨慎投资。").rstrip()
                # Doubao can replay the entire preceding JSON array before the new one.
                # Only strip an exact known prefix between two complete arrays.
                prior = self._last_answer
                if (self.spec.key == "doubao" and prior.startswith("[") and prior.endswith("]")
                        and text.startswith(prior) and text[len(prior):].lstrip().startswith("[")
                        and structured):
                    suffix = text[len(prior):].strip()
                    if isinstance(json.loads(prior), list) and isinstance(json.loads(suffix), list):
                        text = suffix
            if self.shared:
                self._session = session
            return text, {"input": 0, "output": 0}
        except (OSError, ValueError, TypeError, KeyError, AttributeError, StopIteration):
            raise ServiceError("无法和 Agent 的 ACP 接口通信，请检查版本与登录。") from None


def dsh_models(option):
    for group in option["options"]:
        for item in group["options"]:
            provider, model = json.loads(item["value"])
            yield f"{provider}:{model}", f"{group['name']} · {item['name']}", item["value"]
