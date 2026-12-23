"""Rendered-HTML checks for the shared template pieces (readability review)."""
import html
import re
from pathlib import Path

import pytest

import models
from db import get_db

STATIC = Path(__file__).parent.parent / 'static'


def _add(client, names, tags=''):
    client.get('/contacts/new')
    with client.session_transaction() as sess:
        token = sess['_csrf_token']
    for name in names:
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': name, 'tags': tags,
        })


def _hrefs(page: str) -> list[str]:
    return [html.unescape(h) for h in re.findall(r'href="([^"]*)"', page)]


class TestListLinksKeepFilterState:
    def test_pagination_keeps_sort_and_direction(self, client):
        _add(client, ['Ann', 'Ben', 'Cal'])
        page = client.get('/contacts?per_page=1&sort=name&dir=desc').get_data(as_text=True)
        nxt = [h for h in _hrefs(page) if 'page=2' in h]
        assert nxt and 'sort=name' in nxt[0] and 'dir=desc' in nxt[0]

    def test_alphabet_and_tag_links_keep_sort_and_direction(self, client):
        _add(client, ['Ann'], tags='vip')
        page = client.get('/contacts?sort=name&dir=desc').get_data(as_text=True)
        for wanted in ('letter=A', 'tag=vip'):
            links = [h for h in _hrefs(page) if wanted in h]
            assert links, f'no {wanted} link'
            assert all('sort=name' in h and 'dir=desc' in h for h in links)

    def test_unsorted_url_stays_unsorted(self, client):
        """Without sort in the URL the saved default applies; links add none."""
        _add(client, ['Ann', 'Ben'])
        page = client.get('/contacts?per_page=1').get_data(as_text=True)
        nxt = [h for h in _hrefs(page) if 'page=2' in h]
        assert nxt and 'sort=' not in nxt[0]

    def test_bulk_delete_returns_to_the_filtered_list(self, client):
        _add(client, ['Ann', 'Ben'])
        page = client.get('/contacts?q=A&sort=name').get_data(as_text=True)
        form = page[page.index('id="bulk-form"'):]
        ref = html.unescape(re.search(r'name="ref" value="([^"]*)"', form).group(1))
        assert ref == '/contacts?q=A&sort=name'


class TestUnknownSort:
    @pytest.mark.parametrize(('query', 'column', 'direction'), [
        ('sort=bogus', 'name', 'ascending'),
        ('sort=type&dir=bogus', 'type', 'ascending'),
    ])
    def test_the_column_really_sorted_by_is_marked(self, client, query, column, direction):
        """CL-0225: the header says what the list did, not what the URL asked."""
        _add(client, ['Ann', 'Ben'])
        page = client.get(f'/contacts?{query}').get_data(as_text=True)
        marked = re.findall(r'<th [^>]*aria-sort="(\w+)"><a href="[^"]*">(\w+)', page)
        assert marked == [(direction, column.capitalize())]


class TestAvatar:
    def test_non_ascii_initial_uses_the_fallback_class(self, client):
        _add(client, ['Élodie', 'Zed', '9Lives'])
        page = client.get('/contacts').get_data(as_text=True)
        assert 'avatar-É' not in page
        assert 'avatar avatar-other">É' in page
        assert 'avatar avatar-Z">Z' in page
        assert 'avatar avatar-other">9' in page


class TestContactTypeLists:
    def test_every_type_is_offered_on_each_page(self, client, monkeypatch):
        import config
        monkeypatch.setattr(config, 'VALID_CONTACT_TYPES',
                            ('individual', 'company', 'trust'))
        for url in ('/contacts', '/contacts/new', '/settings'):
            page = client.get(url).get_data(as_text=True)
            assert '<option value="trust"' in page, url
            assert '>Trust</option>' in page, url


class TestCustomFieldCaps:
    def test_form_carries_the_model_caps_for_the_script(self, client):
        page = client.get('/contacts/new').get_data(as_text=True)
        assert f'data-max-fields="{models.MAX_CUSTOM_FIELDS}"' in page
        template = page[page.index('<template id="custom-field-template">'):]
        template = template[:template.index('</template>')]
        assert f'maxlength="{models.MAX_CF_NAME_LEN}"' in template
        assert f'maxlength="{models.MAX_CF_VALUE_LEN}"' in template


class TestLineBreaks:
    def _edit_form_value(self, client, cid: int) -> str:
        """The first custom value as a browser reads it from the edit form."""
        page = client.get(f'/contacts/{cid}/edit').get_data(as_text=True)
        return html.unescape(
            re.search(r'<textarea name="cf_value"[^>]*>(.*?)</textarea>', page, re.S).group(1))

    def _save(self, client, cid: int, value: str):
        """Save the form as a browser does: each line break sent as CRLF."""
        with client.session_transaction() as sess:
            token = sess['_csrf_token']
        return client.post(f'/contacts/{cid}', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Ann',
            'cf_name': 'Address', 'cf_value': value.replace('\n', '\r\n'),
        })

    @pytest.mark.parametrize('value', [
        'Street 1\nCity',
        '\n'.join(['x' * 99] * (models.MAX_CF_VALUE_LEN // 100)),
    ], ids=['short', 'near the cap'])
    def test_a_custom_value_survives_an_edit(self, client, value):
        """CL-0186."""
        with client.application.app_context():
            cid = models.create_contact(get_db(), 'individual', 'Ann',
                                        custom_fields=[('Address', value)])
        shown = self._edit_form_value(client, cid)
        assert shown == value
        assert self._save(client, cid, shown).status_code == 302
        with client.application.app_context():
            assert models.get_custom_fields(get_db(), cid)[0]['field_value'] == value

    def test_the_contact_page_keeps_them(self, client):
        """CL-0188, and the same fault on a custom value."""
        with client.application.app_context():
            cid = models.create_contact(get_db(), 'individual', 'Ann', notes='one\ntwo',
                                        custom_fields=[('Address', 'Street\nCity')])
        page = client.get(f'/contacts/{cid}').get_data(as_text=True)
        assert '<dd class="multiline">one\ntwo</dd>' in page
        assert '<dd class="multiline">Street\nCity' in page
        css = (STATIC / 'style.css').read_text(encoding='utf-8')
        assert re.search(r'dd\.multiline \{[^}]*white-space: pre-line', css)


def test_every_style_variable_used_is_defined():
    """CL-0189. A variable app.js sets counts as defined."""
    css = (STATIC / 'style.css').read_text(encoding='utf-8')
    script = (STATIC / 'app.js').read_text(encoding='utf-8')
    defined = set(re.findall(r'(--[\w-]+)\s*:', css))
    defined |= set(re.findall(r"setProperty\(\s*'(--[\w-]+)'", script))
    used = set(re.findall(r'var\((--[\w-]+)', css))
    assert used
    assert used - defined == set()


class TestContactNames:
    """CL-0192: what "Recently viewed" checks its list against."""

    def test_only_existing_contacts_are_named(self, client):
        _add(client, ['Ann', '<b>Ben</b>'])
        got = client.get('/contacts/names?selected=1&selected=2&selected=3&selected=x')
        assert got.get_json() == {'1': 'Ann', '2': '<b>Ben</b>'}

    def test_none_asked_for(self, client):
        assert client.get('/contacts/names').get_json() == {}


class TestMapLink:
    """CL-0308."""

    @staticmethod
    def _page(app, client, field: str, value: str) -> str:
        with app.app_context():
            cid = models.create_contact(
                get_db(), 'individual', 'Ann', custom_fields=[(field, value)])
        return client.get(f'/contacts/{cid}').get_data(as_text=True)

    def test_an_address_links_to_a_map_search_and_says_what_is_sent(self, app, client):
        page = self._page(app, client, 'Address', '1 High St & Co\nCape Town "x"')
        link = re.search(r'<a href="(https://[^"]*)"([^>]*)>Show on map</a>(.*?)</dd>', page, re.S)
        assert link, 'no map link'
        assert link.group(1) == ('https://www.openstreetmap.org/search?query='
                                 '1%20High%20St%20%26%20Co%20Cape%20Town%20%22x%22')
        assert 'rel="noopener noreferrer"' in link.group(2)
        assert 'sends this address to openstreetmap.org' in link.group(3)
        # The link is the only mention of the site as an address: nothing loads.
        assert page.count('//www.openstreetmap.org') == 1

    def test_other_fields_have_no_map_link(self, app, client):
        assert 'openstreetmap' not in self._page(app, client, 'Nickname', '1 High St')
