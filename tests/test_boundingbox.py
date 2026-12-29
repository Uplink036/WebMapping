import io
from unittest import mock

from PIL import Image
from selenium.webdriver.common.by import By

from webmap.boundingbox.capture import (
    TEXT_INPUT_TYPES,
    TEXTBOX_XPATH,
    BoundingBoxCapture,
)


def _make_mock_element(
    tag_name: str,
    element_id: str,
    x: int = 10,
    y: int = 20,
    width: int = 120,
    height: int = 30,
    text: str = "",
    displayed: bool = True,
    attributes: dict[str, str] | None = None,
) -> mock.MagicMock:
    attrs = attributes or {}
    el = mock.MagicMock()
    el.id = element_id
    el.tag_name = tag_name
    el.text = text
    el.location = {"x": x, "y": y}
    el.size = {"width": width, "height": height}
    el.is_displayed.return_value = displayed
    el.get_attribute.side_effect = lambda name: attrs.get(name)
    return el


def _make_capture() -> BoundingBoxCapture:
    capture = BoundingBoxCapture.__new__(BoundingBoxCapture)
    capture.driver = mock.MagicMock()
    capture.db = mock.MagicMock()
    capture._loaded_page = ""
    return capture


def _blank_png(width: int = 400, height: int = 300) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


class TestBoundingBoxCapture:
    def test_textbox_xpath_covers_standard_and_editable_text_boxes(self) -> None:
        assert "//textarea" in TEXTBOX_XPATH
        assert "//input[not(@type)" in TEXTBOX_XPATH
        for input_type in TEXT_INPUT_TYPES:
            assert f"'{input_type}'" in TEXTBOX_XPATH
        assert "@contenteditable" in TEXTBOX_XPATH
        assert "'textbox'" in TEXTBOX_XPATH
        assert "'searchbox'" in TEXTBOX_XPATH
        # Ensure non-text input types are excluded from the text box selector
        for excluded in ("hidden", "checkbox", "radio", "submit", "button", "file"):
            assert f"'{excluded}'" not in TEXTBOX_XPATH

    def test_collect_elements_finds_text_inputs_and_deduplicates(self) -> None:
        capture = _make_capture()
        btn = _make_mock_element("button", "el-btn", text="Search")
        text_input = _make_mock_element(
            "input", "el-input", attributes={"placeholder": "Search products"}
        )
        textarea = _make_mock_element("textarea", "el-ta", text="Notes")
        editable_div = _make_mock_element("div", "el-ce", text="Editable")
        # Simulate an element matching both link and ARIA textbox selectors
        duplicate_link = _make_mock_element("a", "el-link", text="Home")

        def find_elements(by: str, xpath: str) -> list[mock.MagicMock]:
            assert by == By.XPATH
            if xpath == "//button":
                return [btn]
            if xpath == TEXTBOX_XPATH:
                return [text_input, textarea, editable_div, duplicate_link]
            if xpath == "//a":
                return [duplicate_link]
            return []

        capture.driver.find_elements.side_effect = find_elements

        url = "https://example.com/search"
        elements = capture._collect_elements(url)

        assert elements == [btn, text_input, textarea, editable_div, duplicate_link]
        # Page should only be loaded once across all XPath queries for the same URL value
        capture.driver.get.assert_called_once_with(url)

    def test_get_all_by_xpath_uses_value_equality_for_loaded_page(self) -> None:
        capture = _make_capture()
        capture.driver.find_elements.return_value = []
        url_first = "".join(["https://example.com/", "shop"])
        url_second = "".join(["https://example.com/", "shop"])
        assert url_first is not url_second

        capture.get_all_by_xpath(url_first, TEXTBOX_XPATH)
        capture.get_all_by_xpath(url_second, "//button")

        capture.driver.get.assert_called_once_with(url_first)

    def test_get_bbox_extracts_input_placeholder_and_value_text(self) -> None:
        capture = _make_capture()
        search_input = _make_mock_element(
            "input",
            "el-1",
            x=15,
            y=25,
            width=200,
            height=32,
            text="",
            attributes={"placeholder": "Search..."},
        )
        filled_input = _make_mock_element(
            "input",
            "el-2",
            text="",
            attributes={"value": "hello", "placeholder": "Ignored"},
        )
        aria_input = _make_mock_element(
            "div",
            "el-3",
            text="",
            attributes={"aria-label": "Message box"},
        )

        bbox_placeholder = capture.get_bbox(search_input)
        assert bbox_placeholder.x_min == 15
        assert bbox_placeholder.y_min == 25
        assert bbox_placeholder.x_max == 215
        assert bbox_placeholder.y_max == 57
        assert bbox_placeholder.text == "Search..."
        assert bbox_placeholder.name == "input"

        assert capture.get_bbox(filled_input).text == "hello"
        assert capture.get_bbox(aria_input).text == "Message box"

    def test_extract_bboxs_skips_hidden_elements(self) -> None:
        capture = _make_capture()
        visible_input = _make_mock_element("input", "el-vis", displayed=True)
        hidden_input = _make_mock_element("input", "el-hid", displayed=False)

        bboxes = capture._extract_bboxs([visible_input, hidden_input])
        assert len(bboxes) == 1
        assert bboxes[0].name == "input"

    def test_take_bbox_screenshot_loads_page_before_header_measurement(self) -> None:
        capture = _make_capture()
        call_order: list[str] = []

        capture.driver.get.side_effect = lambda u: call_order.append(f"get:{u}")

        def exec_script(script: str) -> int:
            if "scrollTo" in script:
                call_order.append("scroll")
                return 0
            if "devicePixelRatio" in script:
                return 1
            call_order.append("header")
            return 0

        capture.driver.execute_script.side_effect = exec_script
        text_input = _make_mock_element(
            "input", "el-box", x=10, y=10, width=100, height=30
        )
        capture.driver.find_elements.side_effect = lambda by, xpath: (
            [text_input] if xpath == TEXTBOX_XPATH else []
        )
        capture._fullpage_screenshot = mock.MagicMock(return_value=_blank_png())

        png_bytes = capture.take_bbox_screenshot("https://example.com/form")

        assert png_bytes is not None
        assert call_order[0] == "get:https://example.com/form"
        assert "header" in call_order[1:]

    def test_capture_and_save_saves_visible_text_boxes_and_buttons(self) -> None:
        capture = _make_capture()
        capture.db.save_screenshot.return_value = True
        capture.db.save_bounding_boxes.return_value = True
        capture.take_clean_screenshot = mock.MagicMock(return_value=_blank_png())
        capture.take_bbox_screenshot = mock.MagicMock(return_value=_blank_png())

        visible_input = _make_mock_element(
            "input", "el-in", attributes={"placeholder": "Email"}
        )
        hidden_input = _make_mock_element("input", "el-hid", displayed=False)
        btn = _make_mock_element("button", "el-btn", text="Submit")

        def find_elements(by: str, xpath: str) -> list[mock.MagicMock]:
            if xpath == "//button":
                return [btn]
            if xpath == TEXTBOX_XPATH:
                return [visible_input, hidden_input]
            return []

        capture.driver.find_elements.side_effect = find_elements

        assert capture.capture_and_save("https://example.com/login") is True
        saved_url, saved_boxes = capture.db.save_bounding_boxes.call_args[0]
        assert saved_url == "https://example.com/login"
        assert [(b.name, b.text) for b in saved_boxes] == [
            ("button", "Submit"),
            ("input", "Email"),
        ]
