"""反馈详情弹窗关闭按钮与结案按钮的事件绑定回归测试。

历史缺陷：openFeedback 使用 `$('[data-close]', root)` 绑定「结案」动作。
openModal 的右上角 × 同样带 `data-close` 且位于 DOM 更前，querySelector 先命中 ×，
于是点击 × 会同时执行 closeModal 与 openCloseFeedback，弹出「结案反馈」对话框。

本测试锁定修复后的契约：
1. 「结案」动作使用独立标记 data-close-feedback；
2. openFeedback 内不再用通用 [data-close] 选择器绑定结案动作。

运行：python -m pytest tests/test_feedback_modal_close.py
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_JS = ROOT / "frontend" / "assets" / "app.js"


class FeedbackModalCloseBindingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        source = APP_JS.read_text(encoding="utf-8")
        start = source.index("async function openFeedback(")
        end = source.index("async function changeFeedbackStatus(", start)
        cls.open_feedback = source[start:end]

    def test_close_action_uses_dedicated_hook(self) -> None:
        self.assertIn("data-close-feedback>结案", self.open_feedback)
        self.assertIn("$('[data-close-feedback]', root)", self.open_feedback)

    def test_close_action_not_bound_to_generic_data_close(self) -> None:
        self.assertNotIn("$('[data-close]', root)", self.open_feedback)


if __name__ == "__main__":
    unittest.main()
