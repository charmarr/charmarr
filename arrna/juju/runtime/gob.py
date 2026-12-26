# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The part of Go's gob format that Juju's hook tool socket needs.

Every message starts with its length, then a type number. A negative number
means the message describes a type, a positive one that it holds a value.
"""

import socket
from collections.abc import Sequence

BOOL, INT, UINT, BYTES, STRING = 1, 2, 3, 5, 6
_REQUEST, _BODY, _STRINGS = 65, 66, 67

type Value = int | bytes


class ProtocolError(Exception):
    """The other side sent something this code does not understand."""


# --- writing


def _uint(number: int) -> bytes:
    if number < 128:
        return bytes([number])
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
    return bytes([256 - len(raw)]) + raw


def _int(number: int) -> bytes:
    return _uint(~number << 1 | 1 if number < 0 else number << 1)


def _bytes(value: str | bytes) -> bytes:
    raw = value.encode() if isinstance(value, str) else value
    return _uint(len(raw)) + raw


def _message(content: bytes) -> bytes:
    return _uint(len(content)) + content


# In descriptions, 1 means "the next field" and 0 "end of struct".


def _describe_struct(number: int, name: str, fields: Sequence[tuple[str, int]]) -> bytes:
    common = b"\1" + _bytes(name) + b"\1" + _int(number) + b"\0"
    listed = b"".join(b"\1" + _bytes(n) + b"\1" + _int(t) + b"\0" for n, t in fields)
    struct = b"\1" + common + b"\1" + _uint(len(fields)) + listed + b"\0"
    return _message(_int(-number) + b"\3" + struct + b"\0")


def _describe_strings(number: int) -> bytes:
    common = b"\2" + _int(number) + b"\0"
    return _message(_int(-number) + b"\2\1" + common + b"\1" + _int(STRING) + b"\0\0")


def struct(number: int, values: Sequence[object]) -> bytes:
    """Encode a struct. Go leaves out empty fields, and counts the gap instead."""
    content, last = _int(number), -1
    for index, value in enumerate(values):
        if not value:
            continue
        content += _uint(index - last)
        last = index
        if isinstance(value, int):
            content += _uint(int(value))
        elif isinstance(value, str | bytes):
            content += _bytes(value)
        elif isinstance(value, list):
            content += _uint(len(value)) + b"".join(map(_bytes, value))
    return _message(content + b"\0")


DESCRIPTIONS = (
    _describe_struct(_REQUEST, "Request", [("ServiceMethod", STRING), ("Seq", UINT)]),
    _describe_struct(
        _BODY,
        "Request",
        [
            ("ContextId", STRING),
            ("Dir", STRING),
            ("CommandName", STRING),
            ("Args", _STRINGS),
            ("StdinSet", BOOL),
            ("Stdin", BYTES),
            ("Token", STRING),
        ],
    )
    + _describe_strings(_STRINGS),
)


def request(number: int, body: Sequence[object]) -> bytes:
    """Encode call `number`. The first one also describes the types."""
    head, tail = DESCRIPTIONS if number == 1 else (b"", b"")
    return head + struct(_REQUEST, ["Jujuc.Main", number]) + tail + struct(_BODY, body)


# --- reading


class _Message:
    def __init__(self, content: bytes) -> None:
        self._content = content
        self._at = 0

    def take(self, size: int) -> bytes:
        self._at += size
        if self._at > len(self._content):
            raise ProtocolError("message is too short")
        return self._content[self._at - size : self._at]

    def uint(self) -> int:
        first = self.take(1)[0]
        return first if first < 128 else int.from_bytes(self.take(256 - first), "big")

    def signed(self) -> int:
        number = self.uint()
        return ~(number >> 1) if number & 1 else number >> 1

    def text(self) -> bytes:
        return self.take(self.uint())

    def expect(self, *numbers: int) -> None:
        for number in numbers:
            if (found := self.uint()) != number:
                raise ProtocolError(f"expected {number}, found {found}")


class Reader:
    """Reads values from the socket and learns their types on the way."""

    def __init__(self, connection: socket.socket) -> None:
        self._stream = connection.makefile("rb")
        self._types: dict[int, list[tuple[str, int]]] = {}

    def fields(self) -> list[list[tuple[str, int]]]:
        """The fields of every type described so far, sorted."""
        return sorted(self._types.values())

    def value(self) -> dict[str, Value]:
        while True:
            message = self._message()
            number = message.signed()
            if number > 0:
                return self._struct(message, number)
            self._types[-number] = self._description(message)

    def _message(self) -> _Message:
        size = self._exactly(1)[0]
        if size >= 128:
            size = int.from_bytes(self._exactly(256 - size), "big")
        return _Message(self._exactly(size))

    def _exactly(self, size: int) -> bytes:
        data = self._stream.read(size)
        if len(data) != size:
            raise ProtocolError("connection closed")
        return data

    def _description(self, message: _Message) -> list[tuple[str, int]]:
        message.expect(3, 1, 1)
        message.text()
        message.expect(1)
        message.signed()
        message.expect(0, 1)
        fields = []
        for _ in range(message.uint()):
            message.expect(1)
            name = message.text().decode()
            message.expect(1)
            fields.append((name, message.signed()))
            message.expect(0)
        return fields

    def _struct(self, message: _Message, number: int) -> dict[str, Value]:
        fields = self._types.get(number)
        if fields is None:
            raise ProtocolError(f"unknown type {number}")
        values: dict[str, Value] = {}
        index = -1
        while step := message.uint():
            index += step
            if index >= len(fields):
                raise ProtocolError("unknown field")
            name, kind = fields[index]
            if kind in (STRING, BYTES):
                values[name] = message.text()
            elif kind == INT:
                values[name] = message.signed()
            elif kind in (UINT, BOOL):
                values[name] = message.uint()
            else:
                raise ProtocolError(f"field {name} has type {kind}")
        return values
