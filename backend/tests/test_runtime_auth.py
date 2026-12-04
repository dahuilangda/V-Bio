from __future__ import annotations

import unittest

from flask import Flask

from backend.core.auth import token_is_valid


class RuntimeTokenTests(unittest.TestCase):
    def test_only_the_configured_token_is_accepted(self) -> None:
        self.assertTrue(token_is_valid("runtime-secret", "runtime-secret"))
        self.assertFalse(token_is_valid("runtime-secret ", "runtime-secret"))
        self.assertFalse(token_is_valid("", "runtime-secret"))
        self.assertFalse(token_is_valid(None, "runtime-secret"))

    def test_nothing_is_accepted_without_a_configured_token(self) -> None:
        self.assertFalse(token_is_valid("runtime-secret", ""))
        self.assertFalse(token_is_valid("", ""))

    def test_a_non_ascii_header_is_refused_rather_than_raising(self) -> None:
        self.assertFalse(token_is_valid("运行时令牌", "runtime-secret"))
        self.assertFalse(token_is_valid("runtime-secret", "运行时令牌"))


if __name__ == "__main__":
    unittest.main()
