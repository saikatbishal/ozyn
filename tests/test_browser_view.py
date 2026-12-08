"""What the agent sees of the real FreshCart pages: the element list, refs and the pay-button guard."""

import re

import pytest

from agent.browser import locate, looks_like_pay_control, observe
from view_helpers import ref_of


def test_search_page_lists_the_search_box_and_each_add_to_cart_with_its_product(shop, page):
    page.goto(f"{shop}/")
    view = observe(page)
    assert any("input name=q" in e and 'placeholder="Search groceries"' in e for e in view.elements)
    adds = [e for e in view.elements if '"Add to cart"' in e]
    assert len(adds) >= 2
    assert len({re.search(r"\(in: (.*)\)", e).group(1) for e in adds}) == len(adds)  # each one tells which product
    milk = [e for e in adds if "Toned Milk 1 L" in e]
    assert len(milk) == 1 and re.search(r"\(in: [^)]*Toned Milk 1 L", milk[0])


def test_the_cart_link_is_listed_and_hidden_inputs_are_not(shop, page):
    page.goto(f"{shop}/")
    view = observe(page)
    assert any("a id=cart-link href=/cart" in e for e in view.elements)
    assert page.locator("input[type=hidden]").count() > 0  # the page does have some
    assert not any("name=product" in e for e in view.elements)


def test_checkout_lists_the_pay_button_with_its_id(checkout_page):
    view = observe(checkout_page)
    assert any("button id=pay-button" in e and "Pay ₹93" in e for e in view.elements)
    assert "Total ₹93" in view.text
    assert not any("name=expected_total" in e for e in view.elements)


def test_refs_are_renumbered_on_each_observe(shop, page):
    page.goto(f"{shop}/")
    first = observe(page)
    page.goto(f"{shop}/cart")  # a page with fewer elements
    second = observe(page)
    assert len(second.elements) < len(first.elements)
    for number in range(1, len(second.elements) + 1):
        assert second.elements[number - 1].startswith(f"[{number}] ")
    assert page.locator("[data-ozyn-ref]").count() == len(second.elements)


def test_locate_raises_lookup_error_for_a_stale_ref(shop, page):
    page.goto(f"{shop}/")
    view = observe(page)
    stale = len(view.elements)
    assert locate(page, stale)  # fine while it is on the page
    page.goto(f"{shop}/cart")
    observe(page)
    with pytest.raises(LookupError):
        locate(page, stale)


def test_looks_like_pay_control_is_true_only_for_the_pay_button(checkout_page, shop):
    view = observe(checkout_page)
    assert looks_like_pay_control(checkout_page, ref_of(view, r"id=pay-button"))
    assert not looks_like_pay_control(checkout_page, ref_of(view, r"a id=cart-link"))


def test_other_controls_are_not_pay_controls(shop, page):
    page.goto(f"{shop}/?q=milk")
    view = observe(page)
    assert not looks_like_pay_control(page, ref_of(view, r'"Add to cart"'))
    page.goto(f"{shop}/login")
    view = observe(page)
    assert not looks_like_pay_control(page, ref_of(view, r'"Send OTP"'))
    page.fill("input[name=phone]", "9000000001")
    page.click("text=Send OTP")
    view = observe(page)
    assert not looks_like_pay_control(page, ref_of(view, r'"Verify"'))
    page.goto(f"{shop}/?q=milk")
    page.click("[data-product=milk-1l] button")
    page.goto(f"{shop}/cart")
    view = observe(page)
    checkout_lines = [line for line in view.elements if '"Checkout"' in line]
    assert checkout_lines  # the loop below must have something to check
    for line in checkout_lines:
        assert not looks_like_pay_control(page, int(re.match(r"\[(\d+)\]", line).group(1)))


def test_the_qr_code_is_listed_on_the_payment_page(checkout_page):
    checkout_page.click("#pay-button")
    view = observe(checkout_page)
    assert any(e.startswith(f"[{ref_of(view, 'id=upi-qr')}] svg id=upi-qr") for e in view.elements)
