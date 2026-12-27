#!/usr/bin/env python3
"""Tiny OpenAI-compatible mock vision model server for InkPick end-to-end tests.

Listens on 0.0.0.0:18080. POST /v1/chat/completions returns:
- scoring JSON when the system prompt asks for memory_score (the InkTime scoring prompt)
- "正常" for the channel test prompt
- a short Chinese sentence for the side-caption prompt
"""
from __future__ import annotations

import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 18080


def _message_text(msg) -> str:
    content = msg.get("content", "")
    if isinstance(content, list):
        return "".join(str(x.get("text", "")) for x in content if isinstance(x, dict))
    return str(content)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: N802
        print("[mock-vlm] " + (fmt % args), flush=True)

    def _send_json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        try:
            raw = self.rfile.read(length) if length else b""
        except Exception:
            raw = b""
        if self.path.rstrip("/") != "/v1/chat/completions":
            self._send_json(404, {"error": {"message": f"unknown path {self.path}"}})
            return
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            self._send_json(400, {"error": {"message": "invalid json"}})
            return
        # 测试辅助：记录服务商关闭思考的参数，便于验证请求体。
        thinking_fields = {
            k: body[k] for k in ("thinking", "enable_thinking", "reasoning", "reasoning_effort") if k in body
        }
        if thinking_fields:
            print(
                "[mock-vlm] thinking-control " + json.dumps(thinking_fields, ensure_ascii=False),
                flush=True,
            )
        messages = body.get("messages") or []
        system = _message_text(messages[0]) if messages and messages[0].get("role") == "system" else ""
        user_text = ""
        for m in messages:
            if m.get("role") == "user":
                user_text += _message_text(m)
        if "图像识别测试" in system or "只回复两个字" in user_text:
            content = "正常"
        elif "裁剪质检" in system or "裁剪结果" in user_text:
            content = json.dumps({"ok": True, "reason": "测试通过：主要人物完整", "crop": None}, ensure_ascii=False)
        elif "memory_score" in system:
            has_face_context = "已识别人物" in user_text
            has_relation_context = "已识别人物关系" in user_text
            if has_face_context:
                print("[mock-vlm] face-context received", flush=True)
            if has_relation_context:
                print("[mock-vlm] relation-context received", flush=True)
            content = json.dumps(
                {
                    "caption": "这是一张测试照片，画面干净，适合用来验证分析流程。",
                    "type": "日常",
                    "memory_score": 80.0,
                    "beauty_score": 70.0,
                    "reason": "测试用固定评分" + ("（已收到人脸上下文）" if has_face_context else "")
                    + ("（已收到人物关系）" if has_relation_context else ""),
                },
                ensure_ascii=False,
            )
        elif "电子相框" in system or "文案" in system:
            content = "测试一句话文案"
        else:
            content = "正常"
        self._send_json(
            200,
            {
                "id": "chatcmpl-mock-" + secrets.token_hex(6),
                "object": "chat.completion",
                "created": 0,
                "model": body.get("model", "mock-vl"),
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )


if __name__ == "__main__":
    print(f"[mock-vlm] listening on 0.0.0.0:{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
