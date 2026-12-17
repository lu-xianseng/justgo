# -*- coding: utf-8 -*-
"""WebUI 页面能力单元测试（mock Page 验证方法转发，不启动真实浏览器）"""
from unittest import mock

import pytest

from just_go._internal.element import Element
from just_go._internal.web import SyncWebUI


class FakePage:
    """模拟 playwright Page：全部方法为 mock，可断言调用"""

    def __init__(self):
        self.context = mock.Mock()
        self.context.pages = [self]
        self._loc = mock.Mock()
        self.locator = mock.Mock(return_value=self._loc)
        self.evaluate = mock.Mock()
        self.get_by_text = mock.Mock()
        self.get_by_text.return_value.first.wait_for = mock.Mock()
        self.route = mock.Mock()
        self.unroute = mock.Mock()
        self.drag_and_drop = mock.Mock()
        self.screenshot = mock.Mock()
        self.frame_locator = mock.Mock()
        self.wait_for_timeout = mock.Mock()


class FakeOwner:
    """Element 的宿主：只要有 page 属性"""

    def __init__(self, page):
        self.page = page


def make_webui():
    page = FakePage()
    return SyncWebUI(page), page


def make_element(page, selector, desc="测试元素"):
    return Element(FakeOwner(page), selector=selector, desc=desc)


class TestScroll:
    def test_scroll_to_bottom(self):
        w, page = make_webui()
        w.scroll_to_bottom()
        page.evaluate.assert_called_once()
        assert page.evaluate.call_args[0][0].startswith("window.scrollTo")

    def test_scroll_to_locator(self):
        w, page = make_webui()
        w.scroll_to("#list")
        page.locator.assert_called_with("#list")
        page._loc.scroll_into_view_if_needed.assert_called_once()


class TestUpload:
    def test_upload_file(self):
        w, page = make_webui()
        w.upload_file("input[type=file]", r"C:\tmp\a.txt")
        page.locator.assert_called_with("input[type=file]")
        page._loc.set_input_files.assert_called_with(r"C:\tmp\a.txt")


class TestScreenshot:
    def test_screenshot_attaches_to_allure(self):
        w, page = make_webui()
        page.screenshot = mock.Mock(return_value=b"png-bytes")
        with mock.patch("just_go._internal.web.allure.attach") as attach:
            w.screenshot(name="step1")
        page.screenshot.assert_called_once()
        attach.assert_called_once()
        assert attach.call_args[0][0] == b"png-bytes"
        assert attach.call_args[1]["name"] == "step1"


class TestFrame:
    def test_switch_to_frame_returns_frame_locator(self):
        w, page = make_webui()
        fl = w.switch_to_frame("#iframe")
        assert fl is page.frame_locator.return_value
        page.frame_locator.assert_called_with("#iframe")

    def test_exit_frame_returns_page(self):
        w, page = make_webui()
        assert w.exit_frame() is page


class TestMisc:
    def test_wait_for_text(self):
        w, page = make_webui()
        w.wait_for_text("登录成功")
        page.get_by_text.assert_called_with("登录成功", exact=False)
        page.get_by_text.return_value.first.wait_for.assert_called_once()

    def test_get_attribute(self):
        w, page = make_webui()
        page._loc.get_attribute = mock.Mock(return_value="/detail/1")
        assert w.get_attribute("a.link", "href") == "/detail/1"
        page._loc.get_attribute.assert_called_with("href")

    def test_execute_js(self):
        w, page = make_webui()
        page.evaluate = mock.Mock(return_value=42)
        assert w.execute_js("1 + 1") == 42
        page.evaluate.assert_called_with("1 + 1", None)

    def test_mock_route_json(self):
        w, page = make_webui()
        w.mock_route("**/api/login", json={"code": 0})
        page.route.assert_called_once()
        assert page.route.call_args[0][0] == "**/api/login"

    def test_unroute(self):
        w, page = make_webui()
        w.unroute("**/api/login")
        page.unroute.assert_called_with("**/api/login")

    def test_drag_and_drop(self):
        """拖拽走 Locator.drag_to，字符串入参先定位"""
        w, page = make_webui()
        w.drag_and_drop("#src", "#dst")
        page.locator.assert_called_with("#dst")
        page._loc.drag_to.assert_called_once_with(page._loc)


class TestElementPassing:
    """element(...) 声明的 Element 要能直接传给通用方法（此前只认选择器字符串）"""

    def test_scroll_to_accepts_element(self):
        w, page = make_webui()
        w.scroll_to(make_element(page, "#list"))
        page.locator.assert_called_with("#list")
        page._loc.scroll_into_view_if_needed.assert_called_once()

    def test_upload_file_accepts_element(self):
        w, page = make_webui()
        w.upload_file(make_element(page, "input[type=file]"), r"C:\tmp\a.txt")
        page.locator.assert_called_with("input[type=file]")
        page._loc.set_input_files.assert_called_with(r"C:\tmp\a.txt")

    def test_get_attribute_accepts_element(self):
        w, page = make_webui()
        page._loc.get_attribute = mock.Mock(return_value="/detail/1")
        assert w.get_attribute(make_element(page, "a.link"), "href") == "/detail/1"
        page._loc.get_attribute.assert_called_with("href")

    def test_switch_to_frame_accepts_element(self):
        """frame_locator 只收字符串，Element 取选择器表达式"""
        w, page = make_webui()
        fl = w.switch_to_frame(make_element(page, "#iframe"))
        assert fl is page.frame_locator.return_value
        page.frame_locator.assert_called_with("#iframe")

    def test_drag_and_drop_accepts_elements(self):
        w, page = make_webui()
        w.drag_and_drop(make_element(page, "#src"), make_element(page, "#dst"))
        page._loc.drag_to.assert_called_once_with(page._loc)

    def test_switch_to_frame_rejects_selectorless_element(self):
        """没有选择器表达式的 Element 不该把 None 传给 frame_locator"""
        w, page = make_webui()
        el = Element(FakeOwner(page), selector=None, locator=page._loc)
        with pytest.raises(ValueError):
            w.switch_to_frame(el)

    def test_locator_object_passes_through(self):
        """已经是 Locator 的对象不再二次定位"""
        w, page = make_webui()
        loc = mock.Mock()
        w.scroll_to(loc)
        loc.scroll_into_view_if_needed.assert_called_once()
        page.locator.assert_not_called()


class TestTabSwitchRebindsChildPages:
    """切标签后子页面对象必须一起改绑，否则元素动作静默落在旧标签页上"""

    def _page(self, name):
        p = mock.Mock(name=name)
        p.name = name
        p.context = mock.Mock()
        p.context.pages = []
        return p

    def test_switch_to_page_rebinds_children(self):
        class Sub:
            def __init__(self, page):
                self.page = page

        class Export(SyncWebUI):
            def __init__(self, page):
                self.page = page
                self._SyncWebUI__api = None
                self._SyncWebUI__api_context = page.context
                self.login_page = Sub(page)

        p1, p2 = self._page("p1"), self._page("p2")
        obj = Export(p1)
        obj.switch_to_page(p2)
        assert obj.page is p2
        assert obj.login_page.page is p2, "子页面对象仍指向旧标签页"

    def test_nested_child_objects_are_rebound(self):
        """页面对象里再嵌一层组件（page.order_page.dialog）也要改绑"""

        class Inner:
            def __init__(self, page):
                self.page = page

        class Mid:
            def __init__(self, page):
                self.page = page
                self.inner = Inner(page)

        class Export(SyncWebUI):
            def __init__(self, page):
                self.page = page
                self._SyncWebUI__api = None
                self._SyncWebUI__api_context = page.context
                self.mid = Mid(page)

        p1, p2 = self._page("p1"), self._page("p2")
        obj = Export(p1)
        obj.mid.self_ref = obj.mid  # 循环引用不能导致递归爆栈
        obj.switch_to_page(p2)
        assert obj.mid.page is p2
        assert obj.mid.inner.page is p2

    def test_intercept_response_removes_listener_from_original_page(self):
        """被测方法内部切了标签页时，监听仍要从注册它的 page 上摘掉"""

        class Page:
            def __init__(self):
                self.listeners = []

            def on(self, event, handler):
                self.listeners.append(handler)

            def remove_listener(self, event, handler):
                self.listeners.remove(handler)

            def wait_for_load_state(self, *a, **k):
                pass

        p1, p2 = Page(), Page()

        class Obj(SyncWebUI):
            def __init__(self):
                self.page = p1
                self._SyncWebUI__api = None
                self._SyncWebUI__api_context = p1

        obj = Obj()

        @SyncWebUI.intercept_response("/api/x")
        def action(self):
            self.page = p2

        action(obj)
        assert p1.listeners == [], "旧标签页的 response 监听泄漏了"
        assert p2.listeners == []


class TestChainedElementSelector:
    """链式 Element 的 selector 必须带上链式条件（frame_locator 只收字符串）

    这条需要真实浏览器（链式条件是 Playwright 在运行时拼出来的）。CI 只装库、
    不跑 playwright install，所以浏览器不可用时跳过：本机有浏览器时仍然真跑。
    """

    @staticmethod
    def _browser_available() -> bool:
        from playwright.sync_api import sync_playwright

        try:
            with sync_playwright() as p:
                p.chromium.launch(headless=True).close()
            return True
        except Exception:  # noqa: BLE001  未安装浏览器 / 缺系统依赖
            return False

    def test_nth_selector_includes_chain(self):
        from playwright.sync_api import sync_playwright

        from just_go.web import element

        if not self._browser_available():
            pytest.skip("未安装 Playwright 浏览器（playwright install），跳过真实浏览器用例")

        class Ele:
            iframe = element("iframe.list", "iframe")

        class PageObj(SyncWebUI):
            def __init__(self, page):
                self.page = page
                self._SyncWebUI__api = None
                self._SyncWebUI__api_context = page.context

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_content(
                    "<iframe class='list' srcdoc='<p id=a>first</p>'></iframe>"
                    "<iframe class='list' srcdoc='<p id=a>second</p>'></iframe>"
                )
                obj = PageObj(page)
                holder = Ele()
                holder.page = page
                frame = obj.switch_to_frame(holder.iframe.nth(1))
                assert frame.locator("#a").inner_text(timeout=2000) == "second"
            finally:
                browser.close()


class TestCaseControlModuleName:
    """基类豁免只看文件名，不能对整条模块路径做子串判断"""

    def test_base_case_directory_does_not_exempt(self):
        from just_go._internal.controller import CaseControl
        from just_go._internal.errors import CaseError

        def test_other():
            pass

        with pytest.raises(CaseError):
            CaseControl(
                "C",
                (),
                {"__module__": "cases.base_case.test_login_1", "test_other": test_other},
            )

    def test_base_case_file_still_exempt(self):
        from just_go._internal.controller import CaseControl

        # 基类文件本身不校验：不抛异常即为通过
        CaseControl("C", (), {"__module__": "cases.case_base"})


class TestInterceptResponseTabClose:
    """被测方法里关闭当前标签页再切换时，不能等已关闭的页面"""

    def test_close_then_switch_does_not_raise(self):
        from playwright.sync_api import sync_playwright

        if not TestChainedElementSelector._browser_available():
            pytest.skip("未安装 Playwright 浏览器（playwright install），跳过真实浏览器用例")

        class Obj(SyncWebUI):
            def __init__(self, page):
                self.page = page
                self._SyncWebUI__api = None
                self._SyncWebUI__api_context = page.context

            def switch_to_latest_tab(self):
                self.page = self.page.context.pages[-1]

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                ctx = browser.new_context()
                p1 = ctx.new_page()
                p1.set_content("<b>1</b>")
                ctx.new_page().set_content("<b>2</b>")
                obj = Obj(p1)

                @SyncWebUI.intercept_response("/api/x")
                def action(self):
                    self.page.close()
                    self.switch_to_latest_tab()

                action(obj)  # 旧实现在这里抛 TargetClosedError
            finally:
                browser.close()


class TestInterceptResponseListenerCleanup:
    """监听仍要从注册它的 page 上移除（切标签后不能去新 page 上空转）"""

    def test_listener_removed_from_registration_page(self):
        class Page:
            def __init__(self):
                self.listeners = []

            def on(self, event, handler):
                self.listeners.append(handler)

            def remove_listener(self, event, handler):
                self.listeners.remove(handler)

            def wait_for_load_state(self, *a, **k):
                pass

        p1, p2 = Page(), Page()

        class Obj(SyncWebUI):
            def __init__(self):
                self.page = p1
                self._SyncWebUI__api = None
                self._SyncWebUI__api_context = p1

        obj = Obj()

        @SyncWebUI.intercept_response("/api/x")
        def action(self):
            self.page = p2

        action(obj)
        assert p1.listeners == []
        assert p2.listeners == []
