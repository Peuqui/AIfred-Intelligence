"""The text of an HTML mail (email_channel.client._html_text): markup, scripts, styles, the head and comments go, line
breaks stay where blocks end. Since the lxml stubs (Paket 7 follow-up) it reads the text with the text serialization
instead of HtmlElement.text_content (fromstring is typed to return a plain _Element). The expected texts are what the
extraction with text_content gave for the same mails (taken before the change): the text stays the same."""

from __future__ import annotations

import pytest

from aifred.plugins.channels.email_channel.client import _html_text

TEXT_OF = {
    "<html><head><title>T</title><style>p{}</style></head><body><p>Hallo <b>Welt</b>&nbsp;!</p>"
    "<!-- intern --><script>x()</script><div>Zeile<br>zwei</div>Ende</body></html>": "Hallo Welt !\nZeile\nzwei\nEnde",
    "<table><tr><td>1</td><td>2</td></tr><tr><td>3</td></tr></table>Nach der Tabelle": "12\n3\nNach der Tabelle",
    "<p>a<!--x-->b<?pi y?>c</p>": "abc",
    "nur Text ohne   Markup": "nur Text ohne Markup",
    "<ul><li>eins</li><li>zwei &amp; drei</li></ul><h2>Titel</h2>Schluss": "eins\nzwei & drei\nTitel\nSchluss",
    "<!-- nur ein Kommentar -->": "",
}


@pytest.mark.parametrize(("source", "text"), TEXT_OF.items())
def test_the_text_of_a_mail(source: str, text: str) -> None:
    assert _html_text(source) == text
