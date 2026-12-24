"""static/app.js and style.css in a real browser (CL-0199).

Each test loads one page of the running app in headless Chrome, runs a few lines
of JavaScript there after app.js, and checks what they return. No package drives
the browser: the server under test adds the lines to app.js itself, so the page
and its Content-Security-Policy are the ones a user gets, and Chrome prints the
finished page.

A key press made by a script does not move focus or type, so a keyboard test
checks what app.js did with the key.

Without Chrome the tests are skipped, except under scripts/gate.sh, which sets
CONTACT_LIST_REQUIRE_CHROME so that a gate can never pass without running them.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from flask import render_template
from werkzeug.serving import make_server

import models
from db import get_db

_CHROME = next(filter(None, map(shutil.which, (
    'google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser'))), None)

# Runs before app.js. An error in app.js stops everything after it on the page,
# so it must fail the test whatever the test looks at.
_BEFORE = '''
window.pageErrors = [];
window.addEventListener('error', function (e) { window.pageErrors.push(e.message); });
window.addEventListener('unhandledrejection', function (e) {
    window.pageErrors.push(String(e.reason));
});
'''

# Runs after app.js. CHECK is the test's own code, which returns a value.
_AFTER = '''
(async function () {
    var press = function (target, key, more) {   // true when app.js took the key
        return !target.dispatchEvent(new KeyboardEvent('keydown', Object.assign(
            { key: key, bubbles: true, cancelable: true }, more)));
    };
    var tick = function (box, on) {
        box.checked = on;
        box.dispatchEvent(new Event('change', { bubbles: true }));
    };
    var $ = function (sel) { return document.querySelector(sel); };
    var result = {};
    try {
        result.value = await (async function () { CHECK })();
    } catch (e) {
        window.pageErrors.push(String(e));
    }
    result.errors = window.pageErrors;
    var out = document.createElement('pre');
    out.id = 'js-result';
    out.textContent = JSON.stringify(result);
    document.body.appendChild(out);
})();
'''


def _need_chrome() -> None:
    if _CHROME is None:
        if os.environ.get('CONTACT_LIST_REQUIRE_CHROME'):
            pytest.fail('Chrome or Chromium is needed for these tests and was not found')
        pytest.skip('Chrome or Chromium not found')


def _print_page(folder: Path, url: str, width: int = 1200) -> subprocess.CompletedProcess[str]:
    """Open `url` in headless Chrome; stdout is the page once its scripts have run."""
    return subprocess.run(
        [_CHROME, '--headless=new', '--disable-gpu', '--no-first-run',
         '--disable-background-networking', '--disable-component-update',
         f'--user-data-dir={folder / "chrome"}', f'--window-size={width},900',
         # The clock runs ahead until this much page time has passed, so a
         # request the page makes has been answered before the page is printed.
         '--virtual-time-budget=4000', '--dump-dom', url],
        capture_output=True, text=True, encoding='utf-8', timeout=60, check=False,
        env={**os.environ, 'HOME': str(folder), 'XDG_CONFIG_HOME': str(folder)},
    )


@pytest.fixture()
def run_js(app, tmp_path) -> Iterator[Callable[..., Any]]:
    """run_js(path, check): what the JavaScript `check` returns on that page.
    `first` runs before app.js; `width` is the window's, in pixels."""
    _need_chrome()
    script = {'before': '', 'after': ''}
    source = (Path(app.static_folder) / 'app.js').read_text(encoding='utf-8')

    def with_test_script(environ, start_response):
        if environ['PATH_INFO'] != '/static/app.js':
            return app(environ, start_response)
        start_response('200 OK', [('Content-Type', 'text/javascript; charset=utf-8')])
        return [(script['before'] + source + script['after']).encode()]

    server = make_server('127.0.0.1', 0, with_test_script, threaded=True)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()

    def run(path: str, check: str, first: str = '', width: int = 1200) -> Any:
        script['before'] = _BEFORE + first
        script['after'] = _AFTER.replace('CHECK', check)
        done = _print_page(tmp_path, f'http://127.0.0.1:{server.server_port}{path}', width)
        found = re.search(r'<pre id="js-result">(.*?)</pre>', done.stdout, re.S)
        assert found, f'no result from Chrome ({done.returncode}): {done.stderr[-2000:]}'
        result = json.loads(html.unescape(found.group(1)))
        assert result['errors'] == []
        return result.get('value')

    yield run
    server.shutdown()
    thread.join()
    server.server_close()


def _contact(app, name: str, **kwargs: Any) -> int:
    with app.app_context():
        return models.create_contact(get_db(), 'individual', name, **kwargs)


def _use_card_view(app) -> None:
    client = app.test_client()
    client.get('/settings')
    with client.session_transaction() as sess:
        token = sess['_csrf_token']
    page = client.post('/settings', data={'_csrf_token': token, 'view': 'card'},
                       follow_redirects=True).get_data(as_text=True)
    assert 'view-card' in page


class TestHarness:
    @pytest.mark.parametrize('fault', [
        "window.dispatchEvent(new ErrorEvent('error', { message: 'seeded' }));",
        "Promise.reject(new Error('seeded'));",
    ], ids=['thrown', 'in a promise'])
    def test_an_error_in_the_page_script_fails_the_test(self, run_js, fault):
        with pytest.raises(AssertionError, match='seeded'):
            run_js('/contacts', 'await new Promise(function (r) { setTimeout(r, 50); });',
                   first=fault)


def test_a_feature_that_fails_leaves_the_others_working(run_js):
    """CL-0266: here the first feature in app.js throws."""
    got = run_js('/settings', '''
        $('.nav-toggle').click();
        return [window.pageErrors.splice(0), $('.nav-links').classList.contains('open'),
                $('.tabs').classList.contains('js-tabs')];''', first='''
        var find = Document.prototype.querySelectorAll;
        Document.prototype.querySelectorAll = function (sel) {
            if (sel === '.flash') throw new Error('seeded');
            return find.call(this, sel);
        };''')
    assert [len(got[0]), *got[1:]] == [1, True, True]
    assert 'seeded' in got[0][0]


def test_a_confirmed_button_sends_its_own_value(run_js, app):
    """CL-0265."""
    cid = _contact(app, 'Ann')
    got = run_js(f'/contacts/{cid}', '''
        var button = $('[data-confirm]'), sent = [];
        button.name = 'why';
        button.value = 'asked';
        HTMLFormElement.prototype.submit = function () {
            sent.push(new FormData(this).get('why'));
        };
        button.form.addEventListener('submit', function (e) {
            e.preventDefault();
            sent.push(new FormData(this, e.submitter).get('why'));
        });
        for (var i = 0; i < 2; i += 1) {      // asked again each time (CL-0079)
            button.click();
            sent.push($('#confirm-modal').hidden);
            $('#confirm-yes').click();
            await new Promise(function (done) { setTimeout(done, 50); });
        }
        return sent;''')
    assert got == [False, 'asked', False, 'asked']


def test_escape_in_the_confirm_dialog_only_closes_it(run_js, app):
    cid = _contact(app, 'Ann')
    got = run_js(f'/contacts/{cid}', '''
        $('main').insertAdjacentHTML('afterbegin',
            '<div class="flash" id="notice">Saved.<button class="flash-dismiss">x</button></div>');
        $('[data-confirm]').click();
        press(document.body, '/');
        press(document.body, 'Escape');
        var out = [$('#confirm-modal').hidden, !!$('#notice')];
        press(document.body, 'Escape');
        return out.concat(!!$('#notice'));''')
    assert got == [True, True, False]


class TestDuplicatesSelection:
    """CL-0190. Ann and her copy share a name and a phone, so each has two boxes."""

    @pytest.fixture()
    def twins(self, app) -> list[int]:
        return [_contact(app, 'Ann', phones=[('+27 82 555 0101', '')]) for _ in range(2)]

    def test_unticking_one_box_unticks_its_twin(self, run_js, twins):
        got = run_js('/contacts/duplicates', '''
            document.querySelectorAll('.group-select').forEach(function (g) { tick(g, true); });
            tick($('.row-select'), false);
            return {
                boxes: document.querySelectorAll('.row-select').length,
                sent: new FormData($('#bulk-form')).getAll('selected'),
                count: $('#bulk-count').textContent,
                groups: document.querySelectorAll('.group-select:checked').length,
            };''')
        assert got['boxes'] == 4
        assert len(set(got['sent'])) == 1
        assert got['count'] == '1'
        assert got['groups'] == 0

    def test_ticking_every_row_of_a_group_ticks_the_group_box(self, run_js, twins):
        got = run_js('/contacts/duplicates', '''
            var rows = $('table').querySelectorAll('.row-select');
            tick(rows[0], true);
            var before = $('.group-select').checked;
            tick(rows[1], true);
            return [before, $('.group-select').checked, $('#bulk-count').textContent];''')
        assert got == [False, True, '2']


def _at_rest(run_js, width: int) -> dict:
    return run_js('/contacts', '''
        var style = getComputedStyle($('#bulk-form tbody tr'));
        return {left: style.borderLeftColor, top: style.borderTopColor,
                topWidth: style.borderTopWidth};''', width=width)


def test_every_phone_is_under_the_first(run_js, app):
    """CL-0299: a second one took the place of the next heading."""
    cid = _contact(app, 'Ann', phones=[('1', ''), ('2', ''), ('3', '')], notes='x')
    lefts = run_js(f'/contacts/{cid}', '''
        return Array.from(document.querySelectorAll('dd')).map(function (d) {
            return Math.round(d.getBoundingClientRect().left);
        }).concat(Math.round($('dt').getBoundingClientRect().left));''')
    *values, heading = lefts
    assert len(values) == 4
    assert len(set(values)) == 1
    assert values[0] > heading


@pytest.mark.parametrize('layout', ['card view', 'narrow window'])
def test_a_card_has_a_line_on_its_left_edge(run_js, app, layout):
    """CL-0106."""
    _contact(app, 'Ann')
    if layout == 'card view':
        _use_card_view(app)
    card = _at_rest(run_js, 1200 if layout == 'card view' else 500)
    assert card['topWidth'] == '1px'    # drawn as a card, not a table row
    assert card['left'] == card['top']


class TestListSelection:
    def test_boxes_the_browser_ticks_again_show_the_bar(self, run_js, app):
        """CL-0341: after Back, the browser restores ticks and sends no change."""
        _contact(app, 'Ann')
        assert run_js('/contacts', '''
            var out = [$('#bulk-bar').hidden];
            $('.row-select').checked = true;
            window.dispatchEvent(new Event('pageshow'));
            out.push($('#bulk-bar').hidden);
            return out;''') == [True, False]

    def test_select_all_and_clear(self, run_js, app):
        for name in ('Ann', 'Ben'):
            _contact(app, name)
        got = run_js('/contacts', '''
            var state = function () {
                return [$('#select-all').checked,
                        document.querySelectorAll('.row-select:checked').length,
                        $('#bulk-bar').hidden];
            };
            var out = [state()];
            tick($('#select-all'), true); out.push(state());
            tick($('.row-select'), false); out.push(state());
            $('#bulk-clear').click(); out.push(state());
            return out;''')
        assert got == [[False, 0, True], [True, 2, False], [False, 1, False], [False, 0, True]]


@pytest.mark.parametrize(('ticked', 'words'), [
    (1, 'Move 1 selected contact to the trash? You can restore it for 30 days.'),
    (2, 'Move 2 selected contacts to the trash? You can restore them for 30 days.'),
])
def test_a_bulk_delete_says_it_moves_to_the_trash(run_js, app, ticked, words):
    # CL-0300
    for name in ('Ann', 'Ben'):
        _contact(app, name)
    assert run_js('/contacts', f'''
        [...document.querySelectorAll('.row-select')].slice(0, {ticked})
            .forEach(function (box) {{ tick(box, true); }});
        $('#bulk-delete-btn').click();
        return $('#confirm-message').textContent;''') == words


def test_enter_in_the_tag_box_adds_the_tag(run_js, app):
    """CL-0303: Enter anywhere else in the form does nothing, since it would merge."""
    _contact(app, 'Ann')
    got = run_js('/contacts', '''
        tick($('.row-select'), true);
        $('#bulk-form').addEventListener('submit', function (e) {
            e.preventDefault();
            sent.push(e.submitter.getAttribute('formaction') + ' ' + e.submitter.value);
        });
        var sent = [];
        press($('.row-select'), 'Enter');
        press($('#bulk-tags'), 'Enter');
        return sent;''')
    assert got == ['/contacts/bulk-tag add']


class TestCopyEmails:
    """CL-0309. The clipboard is replaced, since headless Chrome has none to give."""

    CLIPBOARD = '''
        window.copied = [];
        Object.defineProperty(navigator, 'clipboard', { value: {
            writeText: function (text) {
                window.copied.push(text);
                return window.refuse ? Promise.reject(new Error('no')) : Promise.resolve();
            } } });'''
    COPY = '''
        $('#bulk-copy-emails').click();
        await new Promise(function (done) { setTimeout(done, 50); });
        var said = $('#bulk-note').textContent;
        if ($('#bulk-status').textContent !== said) said += ' (not announced)';
    '''

    def test_copies_one_list_and_says_how_many_had_none(self, run_js, app):
        _contact(app, 'Ann', emails=[('ann@example.com', '')])
        _contact(app, 'Ben', emails=[('ben@example.com', '')])
        _contact(app, 'Bea', emails=[('BEN@example.com', '')])     # shares Ben's address
        _contact(app, 'Cal')
        got = run_js('/contacts', f'''
            tick($('#select-all'), true);
            {self.COPY}
            tick($('.row-select'), false);
            return [copied, said, $('#bulk-note').textContent];''', first=self.CLIPBOARD)
        assert len(got[0]) == 1
        assert sorted(got[0][0].lower().split(', ')) == ['ann@example.com', 'ben@example.com']
        assert got[1:] == ['Copied 2 email addresses. 1 contact has none.', '']

    def test_nothing_to_copy_leaves_the_clipboard_alone(self, run_js, app):
        _contact(app, 'Cal')
        got = run_js('/contacts', f'''
            tick($('#select-all'), true);
            {self.COPY}
            return [copied, said];''', first=self.CLIPBOARD)
        assert got == [[], 'No email addresses to copy.']

    def test_a_refused_copy_says_so(self, run_js, app):
        _contact(app, 'Ann', emails=[('ann@example.com', '')])
        got = run_js('/contacts', f'''
            tick($('#select-all'), true);
            {self.COPY}
            return said;''', first=self.CLIPBOARD + 'window.refuse = true;')
        assert got == 'Could not copy the email addresses.'

    def test_a_contact_ticked_twice_on_duplicates_is_copied_once(self, run_js, app):
        for _ in range(2):
            _contact(app, 'Ann', emails=[('ann@example.com', '')])
        got = run_js('/contacts/duplicates', f'''
            tick($('.group-select'), true);
            {self.COPY}
            return [copied, said];''', first=self.CLIPBOARD)
        assert got == [['ann@example.com'], 'Copied 1 email address.']


# Whether each control can be seen, and whether any plain heading still shows.
_HEADINGS = '''
    var seen = function (sel) {
        return Array.from(document.querySelectorAll(sel)).map(function (el) {
            return el.checkVisibility() && el.getBoundingClientRect().height > 0;
        });
    };
    return {
        boxes: seen('#select-all, .group-select'),
        words: seen('.th-check span'),
        sorts: seen('th a'),
        plain: seen('th:not(.th-control)'),
    };'''


class TestSeeingWhereYouAre:
    """CL-0340."""

    @pytest.mark.parametrize(('width', 'position'), [(1200, 'sticky'), (600, 'static')])
    def test_the_search_area_is_not_pinned_in_a_narrow_window(
            self, run_js, app, width, position):
        _contact(app, 'Ann')
        assert run_js('/contacts', '''
            return getComputedStyle($('.list-controls')).position;
        ''', width=width) == position

    def test_a_focused_tick_box_has_an_outline(self, run_js, app):
        _contact(app, 'Ann')
        assert run_js('/contacts', '''
            return ['.row-select', '#search-input'].map(function (sel) {
                $(sel).focus({ focusVisible: true });
                var style = getComputedStyle($(sel));
                return style.outlineStyle + ' ' + style.outlineWidth;
            });
        ''') == ['solid 2px', 'solid 2px']


class TestSelectAndSortWithoutTheTable:
    """CL-0187: card view and a narrow window hid the whole heading row."""

    @pytest.fixture(params=['card view', 'narrow window'])
    def width(self, request, app) -> int:
        if request.param == 'narrow window':
            return 500
        _use_card_view(app)
        return 1200

    def test_contacts(self, run_js, app, width):
        _contact(app, 'Ann', emails=[('a@example.com', '')])
        got = run_js('/contacts', _HEADINGS, width=width)
        assert got == {'boxes': [True], 'words': [True], 'sorts': [True, True],
                       'plain': [False] * 3}

    def test_duplicates(self, run_js, app, width):
        for _ in range(2):
            _contact(app, 'Ann')
        got = run_js('/contacts/duplicates', _HEADINGS, width=width)
        assert got == {'boxes': [True], 'words': [True], 'sorts': [], 'plain': [False] * 4}

    def test_the_wide_table_is_as_it_was(self, run_js, app):
        _contact(app, 'Ann')
        got = run_js('/contacts', _HEADINGS)
        assert got == {'boxes': [True], 'words': [False], 'sorts': [True, True],
                       'plain': [True] * 3}


class TestCardLayout:
    """CL-0223: each card was measured after the one before it had been placed,
    so the browser laid the page out again for every card."""

    # Counts the cards measured while any card on the page is already placed.
    WATCH = '''
        window.measured = window.measuredLate = 0;
        var measure = Element.prototype.getBoundingClientRect;
        Element.prototype.getBoundingClientRect = function () {
            if (this.matches('#bulk-form tbody tr')) {
                window.measured += 1;
                if (Array.from(document.querySelectorAll('#bulk-form tbody tr')).some(
                    function (c) { return c.style.top; })) window.measuredLate += 1;
            }
            return measure.call(this);
        };'''

    # Where each card is, against where its column's earlier cards put it.
    CHECK = '''
        var counts = [window.measured, window.measuredLate];
        var wrong = 0, columnsSeen = 0;
        document.querySelectorAll('#bulk-form tbody').forEach(function (tbody) {
            var bottom = {}, columns = 0;
            Array.from(tbody.querySelectorAll('tr')).forEach(function (c) {
                var x = c.style.left, y = parseFloat(c.style.top);
                if (!(x in bottom)) { bottom[x] = 0; columns += 1; }
                if (Math.abs(y - bottom[x]) > 0.1) wrong += 1;
                bottom[x] = y + c.getBoundingClientRect().height + 14;
            });
            columnsSeen = Math.max(columnsSeen, columns);
        });
        return { measured: counts[0], late: counts[1], wrong: wrong, columns: columnsSeen };'''

    @pytest.mark.parametrize('path', ['/contacts', '/contacts/duplicates'])
    def test_every_card_is_measured_before_any_is_placed(self, run_js, app, path):
        _use_card_view(app)
        for name in ('Ann', 'Ben'):
            for i in range(4):
                _contact(app, name, emails=[(f'{name}{i}@example.com', '')] if i % 2 else [])
        got = run_js(path, self.CHECK, first=self.WATCH)
        assert got['measured'] >= 8
        assert got['late'] == 0
        assert got['wrong'] == 0
        assert got['columns'] > 1


class TestSettingsTabs:
    def test_a_bad_value_on_a_hidden_tab_is_shown(self, run_js):
        """CL-0191."""
        got = run_js('/settings', '''
            $('#per_page').value = '0';
            var before = $('#tab-contacts').hidden;
            $('[data-tab-scope] button').click();
            return [before, $('#tab-contacts').hidden, document.activeElement.id,
                    $('#tabbtn-contacts').getAttribute('aria-selected')];''')
        assert got == [True, False, 'per_page', 'true']

    def test_clicking_a_tab_focuses_it(self, run_js):
        """CL-0196: a scripted click moves no focus, as in a browser that does
        not focus a clicked button."""
        got = run_js('/settings', '''
            $('#tabbtn-dates').click();
            var clicked = document.activeElement.id;
            press(document.activeElement, 'ArrowRight');
            return [clicked, document.activeElement.id];''')
        assert got == ['tabbtn-dates', 'tabbtn-contacts']


class TestRecentlyViewed:
    """CL-0192."""

    @staticmethod
    def _stored(*entries: tuple[int, str]) -> str:
        value = json.dumps([{'id': str(i), 'name': n, 'href': f'/contacts/{i}'}
                            for i, n in entries])
        return f"localStorage.setItem('contact_list_recent', {json.dumps(value)});"

    # The list is filled in once the server has answered.
    CHECK = '''
        await new Promise(function (done) { setTimeout(done, 1000); });
        return {
            shown: Array.from(document.querySelectorAll('.recently-viewed-item'))
                .filter(function (a) { return a.checkVisibility(); })
                .map(function (a) { return a.lastChild.textContent.trim(); }),
            hidden: $('#recently-viewed').hidden,
            kept: JSON.parse(localStorage.getItem('contact_list_recent')).map(
                function (r) { return r.name; }),
        };'''

    def test_a_deleted_contact_goes_and_a_renamed_one_is_updated(self, run_js, app):
        ann, ben = _contact(app, 'Ann Smith'), _contact(app, 'Ben')
        got = run_js('/contacts', self.CHECK,
                     first=self._stored((ben, 'Ben'), (999, 'Gone'), (ann, 'Ann')))
        assert got == {'shown': ['Ben', 'Ann Smith'], 'hidden': False,
                       'kept': ['Ben', 'Ann Smith']}

    def test_an_emoji_stays_whole(self, run_js, app):
        cid = _contact(app, '\U0001f600 Joy')
        assert run_js('/contacts', '''
            return $('#recently-viewed .avatar').textContent;
        ''', first=self._stored((cid, '\U0001f600 Joy'))) == '\U0001f600'

    def test_nothing_left_shows_nothing(self, run_js):
        got = run_js('/contacts', self.CHECK, first=self._stored((999, 'Gone')))
        assert got == {'shown': [], 'hidden': True, 'kept': []}

    def test_the_stored_list_shows_when_the_server_cannot_answer(self, run_js):
        got = run_js('/contacts', self.CHECK, first=self._stored((7, 'Ann')) +
                     "window.fetch = function () { return Promise.reject(new Error('down')); };")
        assert got == {'shown': ['Ann'], 'hidden': False, 'kept': ['Ann']}


class TestKeyboard:
    def test_escape_keeps_a_message_without_a_dismiss_button(self, run_js):
        """CL-0193. The page is given one message of each kind, as the
        templates write them."""
        got = run_js('/contacts/new', '''
            var add = function (id, inner) {
                var el = document.createElement('div');
                el.className = 'flash flash-error';
                el.id = id;
                el.innerHTML = inner;
                $('main').prepend(el);
            };
            add('errors', '<ul><li>Name is required.</li></ul>');
            add('notice', 'Saved. <button class="flash-dismiss">x</button>');
            press(document.body, 'Escape');
            return [!!$('#errors'), !!$('#notice')];''')
        assert got == [True, False]

    def test_a_kept_message_does_not_vanish(self, run_js):
        """CL-0319: page time runs 100 times faster, so 6 seconds is soon over."""
        got = run_js('/sync', '''
            await new Promise(function (done) { realTimeout(done, 1000); });
            return [!!$('#kept'), !!$('#passing')];''', first='''
            var realTimeout = window.setTimeout.bind(window);
            window.setTimeout = function (fn, ms) { return realTimeout(fn, ms / 100); };
            [['kept', ' data-keep'], ['passing', '']].forEach(function (m) {
                document.querySelector('main').insertAdjacentHTML('afterbegin',
                    '<div class="flash" id="' + m[0] + '"' + m[1] + '>Done.' +
                    '<button class="flash-dismiss">x</button></div>');
            });''')
        assert got == [True, False]

    def test_moving_a_field_keeps_focus_on_the_button(self, run_js, app):
        """CL-0194."""
        cid = _contact(app, 'Ann', custom_fields=[('a', '1'), ('b', '2')])
        got = run_js(f'/contacts/{cid}/edit', '''
            var names = function () {
                return Array.from(document.querySelectorAll('#custom-fields [name=cf_name]'))
                    .map(function (i) { return i.value; }).join('');
            };
            var out = [];
            [['.move-up', 1], ['.move-down', 0]].forEach(function (step) {
                var btn = document.querySelectorAll('#custom-fields ' + step[0])[step[1]];
                btn.focus();
                btn.click();
                out.push(names(), document.activeElement === btn);
            });
            return out;''')
        assert got == ['ba', True, 'ab', True]

    @pytest.mark.parametrize(('path', 'goes'), [('/contacts', True), ('/contacts/new', False)])
    def test_n_does_not_leave_a_form(self, run_js, path, goes):
        """CL-0341. A click on the link is seen; going there would end the test."""
        got = run_js(path, '''
            var asked = 0, real = document.querySelector.bind(document);
            document.querySelector = function (sel) {
                if (sel.indexOf('/contacts/new') > 0) { asked++; return { href: '#new' }; }
                return real(sel);
            };
            press(document.body, 'n');
            return asked > 0;''')
        assert got is goes

    def test_shortcuts_work_from_a_tick_box(self, run_js, app):
        _contact(app, 'Ann')
        assert run_js('/contacts', '''
            $('.row-select').focus();
            press($('.row-select'), '/');
            var out = [document.activeElement.id];
            out.push(press($('#search-input'), '/'));
            return out;''') == ['search-input', False]

    def test_removing_a_field_moves_focus_to_the_next(self, run_js, app):
        cid = _contact(app, 'Ann', custom_fields=[('a', '1'), ('b', '2')])
        assert run_js(f'/contacts/{cid}/edit', '''
            var second = document.querySelectorAll('.remove-field')[1];
            $('.remove-field').click();
            var out = [document.activeElement === second];
            second.click();
            out.push(document.activeElement.id);
            return out;''') == [True, 'add-field']

    def test_adding_and_removing_a_phone(self, run_js, app):
        """CL-0299: a new row gets a number no other row has, so none is lost."""
        cid = _contact(app, 'Ann', phones=[('1', ''), ('2', 'work'), ('3', '')])
        got = run_js(f'/contacts/{cid}/edit', '''
            var box = $('[name=phone_count]').closest('.extra-values');
            var names = function () {
                return Array.from(box.querySelectorAll('.extra-rows input'))
                    .map(function (i) { return i.name; });
            };
            var out = [];
            var first = box.querySelectorAll('.remove-value')[1];
            box.querySelector('.remove-value').click();
            out.push(document.activeElement === first);
            box.querySelector('.add-value').click();
            out.push(document.activeElement.name, names(), $('[name=phone_count]').value,
                     $('[name=email_count]').value);
            document.querySelectorAll('.extra-rows .remove-value').forEach(function (b) {
                b.click();
            });
            out.push(document.activeElement === box.querySelector('.add-value'));
            return out;''')
        assert got == [True, 'phone_value_2',
                       ['phone_value_1', 'phone_label_1', 'phone_value_2', 'phone_label_2'],
                       '3', '0', True]

    def test_only_the_handle_drags_a_field(self, run_js, app):
        cid = _contact(app, 'Ann', custom_fields=[('a', '1')])
        assert run_js(f'/contacts/{cid}/edit', '''
            var row = $('.custom-field-row'), out = [];
            ['[name=cf_value]', '.drag-handle'].forEach(function (sel) {
                row.querySelector(sel).dispatchEvent(
                    new MouseEvent('mousedown', { bubbles: true }));
                out.push(row.draggable);
            });
            document.dispatchEvent(new MouseEvent('mouseup'));
            out.push(row.draggable);
            return out;''') == [False, True, False]

    def test_a_held_enter_does_not_confirm(self, run_js, app):
        cid = _contact(app, 'Ann')
        assert run_js(f'/contacts/{cid}', '''
            $('[data-confirm]').click();
            return [press(document.activeElement, 'Enter', { repeat: true }),
                    press(document.activeElement, 'Enter')];''') == [True, False]

    def test_tab_stays_in_the_confirm_dialog(self, run_js, app):
        """CL-0195: clicking the message leaves focus on the page itself."""
        cid = _contact(app, 'Ann')
        got = run_js(f'/contacts/{cid}', '''
            $('[data-confirm]').click();
            var out = [$('#confirm-modal').hidden];
            [['', false], ['', true], ['confirm-no', false], ['confirm-yes', true],
             ['confirm-yes', false]].forEach(function (from) {
                document.activeElement.blur();
                if (from[0]) document.getElementById(from[0]).focus();
                var taken = press(document.activeElement, 'Tab', { shiftKey: from[1] });
                out.push([taken, document.activeElement.id]);
            });
            return out;''')
        assert got == [False,
                       [True, 'confirm-yes'], [True, 'confirm-no'],     # from the page
                       [True, 'confirm-yes'], [True, 'confirm-no'],     # round the ends
                       [False, 'confirm-yes']]    # the browser moves it to the next button


def test_the_restart_page_waits_until_the_server_answers(app, tmp_path):
    """CL-0345: a fixed wait of 3 seconds was too short for a packaged start."""
    _need_chrome()
    with app.test_request_context():
        page = render_template('server_action.html', action='restart').encode()
    asked = []

    def server_app(environ, start_response):
        path = environ['PATH_INFO']
        if path.startswith('/static/'):
            return app(environ, start_response)
        if path == '/restarting':
            body, status = page, '200 OK'
        elif path == '/contacts':
            asked.append(path)
            body, status = b'<p>back again</p>', '200 OK' if len(asked) > 2 else '503 Not Yet'
        else:
            body, status = b'', '404 Not Found'     # /favicon.ico
        start_response(status, [('Content-Type', 'text/html')])
        return [body]

    server = make_server('127.0.0.1', 0, server_app, threaded=True)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        done = _print_page(tmp_path, f'http://127.0.0.1:{server.server_port}/restarting')
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    assert 'back again' in done.stdout, done.stderr[-2000:]
    assert len(asked) >= 3
