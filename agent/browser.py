"""How the agent sees a page: the visible text plus a numbered list of the things it can act on.

Everything comes from the live DOM in Chromium. The agent never reads the shop's data or its /mock/* endpoints.
"""

from dataclasses import dataclass

OBSERVE_JS = r"""
() => {
  document.querySelectorAll('[data-ozyn-ref]').forEach(e => e.removeAttribute('data-ozyn-ref'));
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const nodes = document.querySelectorAll(
    'a[href], button, input:not([type=hidden]), select, textarea, [role=button], svg[id], img, canvas');
  const elements = [];
  let n = 0;
  for (const el of nodes) {
    const box = el.getBoundingClientRect();
    if (box.width === 0 && box.height === 0) continue;
    const ref = ++n;
    el.setAttribute('data-ozyn-ref', String(ref));
    const tag = el.tagName.toLowerCase();
    let label = clean(el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('alt') || '');
    let attrs = '';
    if (el.id) attrs += ` id=${el.id}`;
    if (tag === 'a') attrs += ` href=${el.getAttribute('href')}`;
    if (tag === 'input' || tag === 'textarea' || tag === 'select') {
      attrs += ` name=${el.name || ''}`;
      if (el.placeholder) attrs += ` placeholder="${el.placeholder}"`;
      attrs += ` value="${el.value || ''}"`;
    }
    const form = el.form || el.closest('form');
    if (form && (tag === 'button' || el.type === 'submit')) attrs += ` form-action=${form.getAttribute('action') || ''}`;
    // Where the control sits, so "Add to cart" on two products can be told apart.
    let where = '';
    const block = el.closest('[data-product], li, tr, article, .item, .card');
    if (block && block !== el) where = clean(block.innerText).slice(0, 90);
    elements.push(`[${ref}] ${tag}${attrs}${label ? ` "${label.slice(0, 80)}"` : ''}${where ? `  (in: ${where})` : ''}`);
  }
  return {url: location.href, title: document.title, text: clean(document.body.innerText).slice(0, 4000), elements};
}
"""


@dataclass
class Observation:
    url: str
    title: str
    text: str
    elements: list

    def render(self):
        listing = "\n".join(self.elements) or "(nothing to act on)"
        return f"URL: {self.url}\nTitle: {self.title}\n\nPage text:\n{self.text}\n\nElements:\n{listing}"


def observe(page):
    try:
        page.wait_for_load_state("domcontentloaded", timeout=10_000)
    except Exception:
        pass
    data = page.evaluate(OBSERVE_JS)
    return Observation(data["url"], data["title"], data["text"], data["elements"])


def locate(page, ref):
    locator = page.locator(f'[data-ozyn-ref="{int(ref)}"]')
    if locator.count() == 0:
        raise LookupError(f"no element [{ref}] on this page; look at the latest element list")
    return locator.first


def looks_like_pay_control(page, ref):
    """A safety net under the payment gate: a plain click must not be able to pay.

    This is a guard over the page's markup, not a decision about what the user wants.
    """
    return bool(
        locate(page, ref).evaluate(
            r"""el => {
              const text = (el.innerText || el.value || '').toLowerCase();
              const form = el.form || el.closest('form');
              const action = form ? (form.getAttribute('action') || '').toLowerCase() : '';
              const submits = el.tagName === 'BUTTON' || el.type === 'submit';
              return submits && (/\bpay\b/.test(text) || /(^|\/)pay(\/|$|\?)/.test(action));
            }"""
        )
    )


def control_texts(page, ref):
    """What a control says about the amount it submits: its own text, and its form's fields and text."""
    return locate(page, ref).evaluate(
        r"""el => {
          const form = el.form || el.closest('form');
          const texts = [el.innerText || el.value || ''];
          if (form) {
            texts.push(form.innerText || '');
            for (const field of form.elements) texts.push(String(field.value || ''));
          }
          return texts;
        }"""
    )
