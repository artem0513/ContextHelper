"""A private JSON-RPC connection to one local Codex app-server process."""
import json
import queue
import subprocess
import threading
from collections import deque
from typing import Callable


class RpcError(RuntimeError):
    pass


class ServerRequest(RpcError):
    """Meeting sessions never grant requests from the server to run or approve anything."""


class RpcPipe:
    def __init__(self, process: subprocess.Popen, timeout: float):
        self.process = process
        self.timeout = timeout
        self.messages: queue.Queue = queue.Queue()
        self.pending: deque = deque()
        self.request_id = 0
        threading.Thread(target=self.read_stdout, daemon=True).start()
        threading.Thread(target=self.read_stderr, daemon=True).start()

    def read_stdout(self) -> None:
        try:
            for line in self.process.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    self.messages.put(message)
        finally:
            self.messages.put(None)

    def read_stderr(self) -> None:
        for _ in self.process.stderr:
            pass

    def write(self, message: dict) -> None:
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError) as error:
            raise RpcError("Codex closed its input") from error

    def read(self) -> dict:
        try:
            message = self.messages.get(timeout=self.timeout)
        except queue.Empty:
            raise RpcError(f"Codex sent nothing for {self.timeout:g} s") from None
        if message is None:
            raise RpcError("Codex app-server exited")
        if "id" in message and "method" in message:
            raise ServerRequest("Codex requested an action from the client")
        return message

    def request(self, method: str, params: dict, on_notification: Callable[[dict], None] | None = None) -> dict:
        self.request_id += 1
        self.write({"id": self.request_id, "method": method, "params": params})
        while True:
            message = self.read()
            if message.get("id") != self.request_id:
                if on_notification is not None:
                    on_notification(message)
                self.pending.append(message)
                continue
            if "error" in message:
                raise RpcError(f"Codex refused {method}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise RpcError(f"Codex returned an invalid {method} response")
            return result

    def notification(self) -> dict:
        return self.pending.popleft() if self.pending else self.read()
