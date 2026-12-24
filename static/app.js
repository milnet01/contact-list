// Progressive enhancement: the pages work as plain forms and links without this
// file, except for what needs it: bulk select and its bar of actions, the
// confirmation on [data-confirm] buttons (they submit without it), the
// custom-field Add/Remove/move controls, card-view layout, Recently viewed,
// keyboard shortcuts and the Settings tabs.

// Runs one feature. An error in it is reported in the browser's console, and the
// features after it still run (CL-0266).
function startFeature(start) {
    'use strict';
    try { start(); } catch (e) { reportError(e); }
}

startFeature(function () {
    'use strict';

    // =================================================================
    // Flash message dismiss + auto-dismiss
    // =================================================================
    document.querySelectorAll('.flash').forEach(function (flash) {
        var btn = flash.querySelector('.flash-dismiss');
        if (btn) {
            btn.addEventListener('click', function () { flash.remove(); });
        }
        // Auto-dismiss after 6 seconds, but only a message the user can also
        // dismiss. A form's error list has no dismiss button and must stay
        // while the user corrects the form. base.html marks the messages that
        // stay until dismissed: problems, and all of them on some pages.
        if (!btn || flash.hasAttribute('data-keep')) return;
        setTimeout(function () {
            flash.style.transition = 'opacity 0.4s ease';
            flash.style.opacity = '0';
            setTimeout(function () { flash.remove(); }, 400);
        }, 6000);
    });
});

startFeature(function () {
    'use strict';

    // =================================================================
    // Custom confirmation modal (replaces native confirm()). Bulk selection,
    // below, shares this block because it asks through askConfirm.
    // =================================================================
    var modal = document.getElementById('confirm-modal');
    var modalMsg = document.getElementById('confirm-message');
    var modalYes = document.getElementById('confirm-yes');
    var modalNo = document.getElementById('confirm-no');
    var pendingConfirm = null;
    var modalOpener = null;

    // Every dismissal path goes through here, so focus can never be left on an
    // element that has just been hidden -- which strands a keyboard or screen
    // reader user on the document body with no announced context.
    function closeModal(answer) {
        if (!modal || modal.hidden) return;
        modal.hidden = true;
        var opener = modalOpener;
        var resolve = pendingConfirm;
        modalOpener = null;
        pendingConfirm = null;
        if (opener && typeof opener.focus === 'function') { opener.focus(); }
        if (resolve) resolve(answer);
    }

    function askConfirm(message) {
        return new Promise(function (resolve) {
            if (!modal || !modalMsg || !message) {
                resolve(confirm(message || 'Are you sure?')); // fallback
                return;
            }
            modalMsg.textContent = message;
            modalOpener = document.activeElement;
            modal.hidden = false;
            pendingConfirm = resolve;
            modalYes.focus();
        });
    }

    if (modalYes) {
        modalYes.addEventListener('click', function () { closeModal(true); });
    }
    if (modalNo) {
        modalNo.addEventListener('click', function () { closeModal(false); });
    }
    if (modal) {
        modal.addEventListener('click', function (e) {
            if (e.target === modal) { closeModal(false); }
        });
    }

    // Focus trap. `aria-modal` tells assistive technology the rest of the page
    // is inert; without this, Tab walks out of the dialog anyway and the promise
    // is false. Called for a Tab pressed anywhere: clicking the message leaves
    // focus on the page body, outside the dialog (CL-0195).
    function keepTabInModal(e) {
        if (!modalYes || !modalNo) return;
        var outside = !modal.contains(document.activeElement);
        if (e.shiftKey && (outside || document.activeElement === modalYes)) {
            e.preventDefault();
            modalNo.focus();
        } else if (!e.shiftKey && (outside || document.activeElement === modalNo)) {
            e.preventDefault();
            modalYes.focus();
        }
    }

    // While the confirmation dialog is open it is the only thing on the page
    // that answers a key -- which is what `aria-modal` promises. Stopping the
    // event keeps it from the keyboard shortcuts, so pressing "n" at a delete
    // prompt does not navigate away. That needs this listener added before theirs.
    document.addEventListener('keydown', function (e) {
        if (!modal || modal.hidden) return;
        e.stopImmediatePropagation();
        // The Enter still held down from the button that opened the dialog.
        if (e.repeat && e.key === 'Enter') { e.preventDefault(); }
        else if (e.key === 'Escape') { closeModal(false); }
        else if (e.key === 'Tab') { keepTabInModal(e); }
    });

    // data-confirm attribute handler using custom modal
    document.querySelectorAll('[data-confirm]').forEach(function (button) {
        var confirming = false;
        button.addEventListener('click', function (e) {
            if (confirming) {
                confirming = false;
                return; // allow the native action
            }
            var msg = button.getAttribute('data-confirm');
            if (!msg) return;  // before preventDefault, or an empty message makes the control inert
            e.preventDefault();
            askConfirm(msg).then(function (confirmed) {
                if (!confirmed) return;
                // A submit button submits its form as a click would, sending its
                // own name, value and formaction (CL-0265).
                if (button.type === 'submit' && button.form) {
                    button.form.requestSubmit(button);
                } else {
                    // Arm only the re-click, which disarms it synchronously.
                    // Armed for a form submit, it would stay armed when the page
                    // does not navigate, and the next click would skip the
                    // confirmation (CL-0079).
                    confirming = true;
                    button.click();
                }
            });
        });
    });

    // =================================================================
    // Bulk selection
    // =================================================================
    var selectAll = document.getElementById('select-all');
    var bulkBar = document.getElementById('bulk-bar');
    var bulkCount = document.getElementById('bulk-count');
    var bulkClear = document.getElementById('bulk-clear');
    var bulkStatus = document.getElementById('bulk-status');
    var bulkNote = document.getElementById('bulk-note');
    var rowSelects = document.querySelectorAll('.row-select');
    var lastCount = 0;

    // Tick or untick these boxes and every other box of the same contacts.
    // /contacts/duplicates renders three independent bucketings (name, email,
    // phone), so a contact duplicated by two of them has two boxes with the same
    // value, and either one left ticked would send the contact (CL-0190).
    function setSelected(boxes, on) {
        var ids = {};
        boxes.forEach(function (cb) { ids[cb.value] = true; });
        rowSelects.forEach(function (cb) { if (ids[cb.value]) cb.checked = on; });
        // Then make each "select all" or group box say whether all its rows are.
        if (selectAll) selectAll.checked = allChecked(rowSelects);
        document.querySelectorAll('.group-select').forEach(function (gs) {
            gs.checked = allChecked(groupRows(gs));
        });
        updateBulkBar();
    }

    function allChecked(boxes) {
        return Array.from(boxes).every(function (cb) { return cb.checked; });
    }

    function groupRows(groupBox) {
        return groupBox.closest('table').querySelectorAll('.row-select');
    }

    // Count DISTINCT contact ids, not checkboxes, for the same reason.
    function selectedCount() {
        var ids = {};
        document.querySelectorAll('.row-select:checked').forEach(function (cb) {
            ids[cb.value] = true;
        });
        return Object.keys(ids).length;
    }

    function updateBulkBar() {
        if (!bulkBar) return;
        bulkNote.textContent = '';
        var count = selectedCount();
        if (count > 0) {
            bulkBar.hidden = false;
            bulkCount.textContent = count;
        } else {
            bulkBar.hidden = true;
        }
        // Announce only a change, so a page load says nothing (CL-0084).
        if (bulkStatus && count !== lastCount) {
            bulkStatus.textContent = count > 0 ? count + ' selected' : 'Selection cleared';
        }
        lastCount = count;
    }

    // Going back to the page, the browser ticks the boxes again without a word.
    window.addEventListener('pageshow', function () {
        if (selectedCount() !== lastCount) updateBulkBar();
    });

    if (selectAll) {
        selectAll.addEventListener('change', function () {
            setSelected(rowSelects, selectAll.checked);
        });
    }
    rowSelects.forEach(function (cb) {
        cb.addEventListener('change', function () { setSelected([cb], cb.checked); });
    });

    // Group-select checkboxes (duplicates page — select all in one table)
    document.querySelectorAll('.group-select').forEach(function (gs) {
        gs.addEventListener('change', function () {
            setSelected(groupRows(gs), gs.checked);
        });
    });
    if (bulkClear) {
        bulkClear.addEventListener('click', function () { setSelected(rowSelects, false); });
    }

    // Shown in the bar and read out, until the selection changes.
    function say(text) {
        bulkNote.textContent = text;
        bulkStatus.textContent = text;
    }

    // Copy the ticked contacts' email addresses as one list for a mail program's
    // "To" box (CL-0309). An address two contacts share is copied once.
    function copyEmails() {
        var contacts = {}, emails = {}, none = 0;
        document.querySelectorAll('.row-select:checked').forEach(function (cb) {
            contacts[cb.value] = cb.dataset.email;
        });
        Object.keys(contacts).forEach(function (id) {
            var email = contacts[id];
            if (email) emails[email.toLowerCase()] = email;
            else none += 1;
        });
        var list = Object.keys(emails).map(function (key) { return emails[key]; });
        if (!list.length) {
            say('No email addresses to copy.');
            return;
        }
        navigator.clipboard.writeText(list.join(', ')).then(function () {
            say('Copied ' + list.length + ' email address' + (list.length !== 1 ? 'es' : '') + '.' +
                (none ? ' ' + none + (none !== 1 ? ' contacts have' : ' contact has') + ' none.' : ''));
        }, function () { say('Could not copy the email addresses.'); });
    }

    var bulkCopy = document.getElementById('bulk-copy-emails');
    if (bulkCopy) bulkCopy.addEventListener('click', copyEmails);
    var bulkDeleteBtn = document.getElementById('bulk-delete-btn');
    var bulkForm = document.getElementById('bulk-form');
    // Enter in a checkbox would submit the form (merge); only the buttons do
    // that. In the tag box it adds the tag. Enter on a link or button must
    // still activate it.
    if (bulkForm) {
        bulkForm.addEventListener('keydown', function (e) {
            if (e.key !== 'Enter' || e.target.tagName !== 'INPUT') return;
            e.preventDefault();
            if (e.target.id === 'bulk-tags') document.getElementById('bulk-tag-add').click();
        });
    }
    if (bulkDeleteBtn && bulkForm) {
        bulkDeleteBtn.addEventListener('click', function () {
            var count = selectedCount();
            if (count === 0) return;
            askConfirm('Move ' + count + ' selected contact' + (count !== 1 ? 's' : '') +
                ' to the trash? You can restore ' + (count !== 1 ? 'them' : 'it') + ' for 30 days.').then(function (confirmed) {
                if (confirmed) {
                    bulkForm.submit();
                }
            });
        });
    }
});

startFeature(function () {
    'use strict';

    // =================================================================
    // Keyboard shortcuts
    // =================================================================
    document.addEventListener('keydown', function (e) {
        // Ctrl+N, Alt+S and the like belong to the browser and the OS, not to
        // the single-character shortcuts below (CL-0084).
        if (e.ctrlKey || e.metaKey || e.altKey) return;

        // Don't capture when typing in inputs. A tick box takes no typing.
        var tag = (e.target.tagName || '').toLowerCase();
        var tickBox = tag === 'input' && /^(checkbox|radio)$/.test(e.target.type);
        if ((tag === 'input' && !tickBox) || tag === 'textarea' || tag === 'select') {
            if (e.key === 'Escape') { e.target.blur(); }
            return;
        }

        if (e.key === '/' || e.key === 's') {
            var searchInput = document.getElementById('search-input');
            if (searchInput) {
                e.preventDefault();
                searchInput.focus();
            }
        } else if (e.key === 'n' && !document.querySelector('.form-actions')) {
            // Navigate to new contact, but not away from a form being filled in
            window.location.href = document.querySelector('a[href*="/contacts/new"]')?.href || '/contacts/new';
        } else if (e.key === 'Escape') {
            // Dismiss the messages that can be dismissed, not a form's error list.
            document.querySelectorAll('.flash').forEach(function (f) {
                if (f.querySelector('.flash-dismiss')) f.remove();
            });
        }
    });
});

startFeature(function () {
    'use strict';

    // =================================================================
    // Mobile hamburger toggle
    // =================================================================
    var navToggle = document.querySelector('.nav-toggle');
    var navLinks = document.querySelector('.nav-links');
    if (navToggle && navLinks) {
        navToggle.addEventListener('click', function () {
            var open = navLinks.classList.toggle('open');
            navToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        });
    }
});

startFeature(function () {
    'use strict';

    // =================================================================
    // Recently viewed (localStorage)
    // =================================================================
    var recentContainer = document.getElementById('recently-viewed');
    var RECENT_KEY = 'contact_list_recent';
    var MAX_RECENT = 5;

    function getRecent() {
        // The try guards the PARSE; it does not guard the SHAPE. JSON.parse of a
        // tampered or legacy value yields any JSON type, and the callers below
        // then throw on .filter or .name -- so there is no "Recently viewed" until
        // the user clears storage.
        var parsed;
        try { parsed = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]'); }
        catch { return []; }
        if (!Array.isArray(parsed)) return [];
        return parsed.filter(function (r) {
            return r && typeof r.id === 'string'
                && typeof r.name === 'string'
                && typeof r.href === 'string';
        });
    }

    function saveRecent(list) {
        try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); }
        catch { /* quota exceeded */ }
    }

    // Track current contact detail page
    var detailMatch = window.location.pathname.match(/^\/contacts\/(\d+)$/);
    if (detailMatch) {
        var contactId = detailMatch[1];
        var nameEl = document.querySelector('.detail-header h1');
        if (nameEl) {
            var recent = getRecent();
            // Remove existing entry for this contact
            recent = recent.filter(function (r) { return r.id !== contactId; });
            recent.unshift({ id: contactId, name: nameEl.textContent.trim(), href: window.location.pathname });
            if (recent.length > MAX_RECENT) recent = recent.slice(0, MAX_RECENT);
            saveRecent(recent);
        }
    }

    // Fill the "Recently viewed" row, or hide it when there is nothing to show.
    function showRecent(shown) {
        recentContainer.hidden = shown.length === 0;
        if (shown.length > 0) {
            // Build with createElement/textContent (not innerHTML) so a contact
            // name containing HTML can never be re-parsed as markup.
            var titleEl = document.createElement('div');
            titleEl.className = 'recently-viewed-title';
            titleEl.textContent = 'Recently viewed';

            var listEl = document.createElement('div');
            listEl.className = 'recently-viewed-list';

            shown.forEach(function (r) {
                // Same rule as the avatar macro in templates/_macros.html.
                // Array.from keeps an emoji whole; charAt would halve it.
                var initial = (Array.from(r.name)[0] || '?').toUpperCase();
                var cls = /^[A-Z]$/.test(initial) ? 'avatar-' + initial : 'avatar-other';
                var link = document.createElement('a');
                link.setAttribute('href', r.href);
                link.className = 'recently-viewed-item';
                var avatar = document.createElement('span');
                avatar.className = 'avatar ' + cls;
                avatar.textContent = initial;
                link.appendChild(avatar);
                link.appendChild(document.createTextNode(' ' + r.name));
                listEl.appendChild(link);
            });

            recentContainer.replaceChildren(titleEl, listEl);
        }
    }

    // On the list page, show the stored list at once, so nothing moves later, then
    // correct it from the server: a contact may have been deleted, merged away or
    // renamed since, here or by a Google sync (CL-0192).
    if (recentContainer && window.location.pathname === '/contacts') {
        var stored = getRecent();
        showRecent(stored);
        if (stored.length > 0) {
            var query = new URLSearchParams(stored.map(function (r) { return ['selected', r.id]; }));
            fetch('/contacts/names?' + query).then(function (response) {
                if (!response.ok) throw new Error('HTTP ' + response.status);
                return response.json();
            }).then(function (names) {
                var current = stored.filter(function (r) { return r.id in names; });
                current.forEach(function (r) { r.name = names[r.id]; });
                saveRecent(current);
                showRecent(current);
            }).catch(function () { /* no answer: the stored list stays */ });
        }
    }
});

startFeature(function () {
    'use strict';

    // =================================================================
    // Card-view masonry (row-major) + checkerboard
    // -----------------------------------------------------------------
    // Deal each card into column (i % columns) so cards read left-to-right
    // and wrap to the next row, then stack each at its column's running
    // bottom (absolutely positioned: left, top and width set per card) so columns
    // still pack tightly. Because each card's (row, column) is known, tint a
    // true checkerboard that stays consistent at any column count. Degrades
    // to the plain aligned grid in style.css when JS is absent.
    // =================================================================
    var cardMasonryTimer = null;

    var CARD_GAP = 14;    // px, ~0.85rem — matches the grid gap in style.css
    var CARD_MIN = 240;   // px, min card width — matches the grid minmax()

    function layoutCardMasonry() {
        if (!document.body.classList.contains('view-card')) return;
        var form = document.getElementById('bulk-form');
        if (!form) return;
        // Every tbody, not the first: the duplicates page has one per group
        // (CL-0079).
        var groups = Array.prototype.map.call(
            form.querySelectorAll('tbody'), function (tbody) {
                return { tbody: tbody, cards: Array.prototype.slice.call(tbody.querySelectorAll('tr')) };
            }).filter(function (g) { return g.cards.length; });

        // Each step below runs for every group before the next step starts, so
        // sizes are never read between writes: a read after a write makes the
        // browser lay the whole page out again (CL-0223).

        // Drop to natural flow to read each container's true content width.
        groups.forEach(function (g) {
            g.tbody.classList.remove('masonry');
            g.cards.forEach(function (c) {
                c.style.left = c.style.top = c.style.width = '';
            });
            g.tbody.style.height = '';
        });
        groups.forEach(function (g) { g.width = g.tbody.getBoundingClientRect().width; });
        groups = groups.filter(function (g) { return g.width; });

        // Fix each card to its column width first, so height is measured with
        // the final text-wrap width.
        groups.forEach(function (g) {
            g.columns = Math.max(1, Math.floor((g.width + CARD_GAP) / (CARD_MIN + CARD_GAP)));
            g.colWidth = (g.width - (g.columns - 1) * CARD_GAP) / g.columns;
            g.tbody.classList.add('masonry');
            g.cards.forEach(function (c) { c.style.width = g.colWidth + 'px'; });
        });
        groups.forEach(function (g) {
            g.heights = g.cards.map(function (c) { return c.getBoundingClientRect().height; });
        });
        groups.forEach(placeCards);
    }

    // Deal cards left-to-right (col = i % columns), stacking each at its
    // column's running bottom. (row + col) parity gives a consistent
    // checkerboard that holds at any column count.
    function placeCards(g) {
        var colY = new Array(g.columns).fill(0);
        g.cards.forEach(function (card, i) {
            var col = i % g.columns;
            var row = Math.floor(i / g.columns);
            card.style.left = (col * (g.colWidth + CARD_GAP)) + 'px';
            card.style.top = colY[col] + 'px';
            colY[col] += g.heights[i] + CARD_GAP;
            card.classList.toggle('card-alt', (row + col) % 2 === 1);
        });
        // Absolute cards don't contribute height; size the container so the
        // page and footer flow below the tallest column.
        g.tbody.style.height = (Math.max.apply(null, colY) - CARD_GAP) + 'px';
    }

    function scheduleCardMasonry() {
        clearTimeout(cardMasonryTimer);
        cardMasonryTimer = setTimeout(layoutCardMasonry, 80);
    }

    if (document.body.classList.contains('view-card')) {
        window.addEventListener('resize', scheduleCardMasonry);
        layoutCardMasonry();
    }
});

// =====================================================================
// More emails and phones on the contact form (CL-0299)
// =====================================================================
startFeature(function () {
    'use strict';
    document.querySelectorAll('.extra-values').forEach(function (box) {
        var count = box.querySelector('input[type="hidden"]');
        var rows = box.querySelector('.extra-rows');
        var template = box.querySelector('template');
        var addBtn = box.querySelector('.add-value');

        // Each new row gets a number not used before. The server skips the gap a
        // removed row leaves, so nothing is numbered again.
        addBtn.addEventListener('click', function () {
            var row = template.content.firstElementChild.cloneNode(true);
            row.querySelectorAll('input').forEach(function (input) {
                input.name = input.name.replace(/N$/, count.value);
            });
            count.value = Number(count.value) + 1;
            rows.appendChild(row);
            row.querySelector('input').focus();
        });

        rows.addEventListener('click', function (e) {
            if (!e.target.classList.contains('remove-value')) return;
            var row = e.target.closest('.value-row');
            var near = row.nextElementSibling || row.previousElementSibling;
            row.remove();
            (near ? near.querySelector('.remove-value') : addBtn).focus();
        });
    });
});

// =====================================================================
// Dynamic custom field rows (with drag-and-drop) — its OWN block: it
// returns early on every page without #custom-fields (only the contact
// form has it), so keep every page-wide feature out of it.
// =====================================================================
startFeature(function () {
    'use strict';
    var container = document.getElementById('custom-fields');
    var addBtn = document.getElementById('add-field');
    var rowTemplate = document.getElementById('custom-field-template');
    if (!container || !addBtn || !rowTemplate) {
        return;
    }
    // The cap comes from the server (models.MAX_CUSTOM_FIELDS); the rows'
    // input lengths are already in the markup the template carries.
    var MAX_CUSTOM_FIELDS = parseInt(container.getAttribute('data-max-fields'), 10);
    var dragSrcRow = null;

    function rowCount() {
        return container.querySelectorAll('.custom-field-row').length;
    }

    // At the cap the button is disabled rather than answering with a message.
    function syncAddButton() {
        var full = rowCount() >= MAX_CUSTOM_FIELDS;
        addBtn.disabled = full;
        addBtn.title = full ? 'Maximum ' + MAX_CUSTOM_FIELDS + ' custom fields allowed.' : '';
    }

    // Only the handle drags. A row that always could was dragged by an attempt
    // to select text in its boxes.
    document.addEventListener('mouseup', function () {
        container.querySelectorAll('[draggable]').forEach(function (row) {
            row.removeAttribute('draggable');
        });
    });

    function makeDraggable(row) {
        row.querySelector('.drag-handle').addEventListener('mousedown', function () {
            row.setAttribute('draggable', 'true');
        });
        row.addEventListener('dragstart', function (e) {
            dragSrcRow = this;
            this.classList.add('dragging');
            e.dataTransfer.effectAllowed = 'move';
            e.dataTransfer.setData('text/plain', '');
        });
        row.addEventListener('dragend', function () {
            this.classList.remove('dragging');
            this.removeAttribute('draggable');
            container.querySelectorAll('.custom-field-row').forEach(function (r) {
                r.classList.remove('drag-over');
            });
            dragSrcRow = null;
        });
        row.addEventListener('dragover', function (e) {
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            if (dragSrcRow && dragSrcRow !== this) {
                this.classList.add('drag-over');
            }
        });
        row.addEventListener('dragleave', function () {
            this.classList.remove('drag-over');
        });
        row.addEventListener('drop', function (e) {
            e.preventDefault();
            this.classList.remove('drag-over');
            if (!dragSrcRow || dragSrcRow === this) return;
            var rows = Array.from(container.querySelectorAll('.custom-field-row'));
            var srcIdx = rows.indexOf(dragSrcRow);
            var dstIdx = rows.indexOf(this);
            if (srcIdx < dstIdx) {
                container.insertBefore(dragSrcRow, this.nextElementSibling);
            } else {
                container.insertBefore(dragSrcRow, this);
            }
        });
    }

    function moveButton(kind, glyph, label) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn btn-small btn-secondary ' + kind;
        btn.textContent = glyph;
        btn.setAttribute('aria-label', label);
        return btn;
    }

    // Give a row (saved or new) its drag handle, move buttons and dragging.
    // The server markup has only the inputs and Remove; the rest is added here
    // so a page without JS shows no control that does nothing.
    function decorateRow(row) {
        var removeBtn = row.querySelector('.remove-field');
        if (removeBtn && !row.querySelector('.move-up')) {
            var downBtn = moveButton('move-down', '\u25BC', 'Move field down');
            row.insertBefore(downBtn, removeBtn);
            row.insertBefore(moveButton('move-up', '\u25B2', 'Move field up'), downBtn);
        }
        if (!row.querySelector('.drag-handle')) {
            var handle = document.createElement('span');
            handle.className = 'drag-handle';
            handle.textContent = '\u2817';
            // Mouse-only; the Move up/down buttons are the keyboard and
            // screen-reader route, so the handle is hidden from assistive tech.
            handle.setAttribute('aria-hidden', 'true');
            handle.title = 'Drag to reorder';
            row.insertBefore(handle, row.firstChild);
        }
        makeDraggable(row);
    }

    container.querySelectorAll('.custom-field-row').forEach(decorateRow);
    syncAddButton();

    addBtn.addEventListener('click', function () {
        if (rowCount() >= MAX_CUSTOM_FIELDS) return;
        var row = rowTemplate.content.firstElementChild.cloneNode(true);
        decorateRow(row);
        container.appendChild(row);
        syncAddButton();
        row.querySelector('input[name="cf_name"]').focus();
    });

    container.addEventListener('click', function (e) {
        var target = e.target;
        var row = target.closest('.custom-field-row');
        if (!row) return;

        if (target.classList.contains('remove-field')) {
            var near = row.nextElementSibling || row.previousElementSibling;
            row.remove();
            syncAddButton();
            (near ? near.querySelector('.remove-field') : addBtn).focus();
        } else if (target.classList.contains('move-up')) {
            var prev = row.previousElementSibling;
            if (prev && prev.classList.contains('custom-field-row')) {
                container.insertBefore(row, prev);
                target.focus();   // moving the row dropped it (CL-0194)
            }
        } else if (target.classList.contains('move-down')) {
            var next = row.nextElementSibling;
            if (next && next.classList.contains('custom-field-row')) {
                container.insertBefore(next, row);
                target.focus();
            }
        }
    });
});

// =====================================================================
// Sticky filter bar offset + back-to-top button (CL-0048) — its OWN block:
// both run on every page, so neither may share a block that returns early
// (as the custom-fields block above does).
// =====================================================================
startFeature(function () {
    'use strict';

    // The filter/search bar (.list-controls) sticks below the sticky header;
    // publish the header's real height so its `top` matches on every theme /
    // viewport instead of a hardcoded guess.
    var pageHeader = document.querySelector('header');
    function setHeaderHeight() {
        if (pageHeader) {
            document.documentElement.style.setProperty(
                '--header-h', pageHeader.offsetHeight + 'px');
        }
    }
    setHeaderHeight();
    window.addEventListener('resize', setHeaderHeight);

    var backToTop = document.getElementById('back-to-top');
    if (backToTop) {
        var toggleBackToTop = function () {
            backToTop.hidden = window.scrollY < 400;
        };
        toggleBackToTop();
        window.addEventListener('scroll', toggleBackToTop, { passive: true });
        backToTop.addEventListener('click', function () {
            // DESIGN.md §10 promises prefers-reduced-motion support; style.css
            // covers animations and transitions but cannot reach a programmatic
            // smooth scroll, so it is honoured here.
            var reduce = window.matchMedia
                && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
            window.scrollTo({ top: 0, behavior: reduce ? 'auto' : 'smooth' });
        });
    }
});

// =====================================================================
// Tabs (CL-0047) — its OWN block, for the same reason: it must run on the
// Settings page.
// =====================================================================
startFeature(function () {
    'use strict';
    document.querySelectorAll('.tabs').forEach(function (tabs) {
        var tabList = tabs.querySelectorAll('.tab');
        if (!tabList.length) return;
        tabs.classList.add('js-tabs');   // reveal the bar (CSS hides it by default)

        function panelFor(tab) {
            return document.getElementById(tab.getAttribute('aria-controls'));
        }
        // The Save action row is shown only on the tabs inside its form.
        var saveRow = tabs.querySelector('[data-tab-scope="settings-save"]');

        function select(tab, focus) {
            tabList.forEach(function (t) {
                var on = t === tab;
                t.setAttribute('aria-selected', on ? 'true' : 'false');
                t.tabIndex = on ? 0 : -1;
                var panel = panelFor(t);
                if (panel) panel.hidden = !on;
            });
            if (saveRow) saveRow.hidden = !saveRow.closest('form').contains(panelFor(tab));
            if (focus) tab.focus();
        }

        // Initial state: honour the pre-selected tab (first), hide the rest.
        var selected = tabs.querySelector('.tab[aria-selected="true"]') || tabList[0];
        select(selected, false);

        // The browser cannot show its message on a value it refuses while that
        // value's tab is hidden, so Save seemed to do nothing. Open the tab first
        // (CL-0191). `invalid` does not bubble, hence the capture.
        tabs.addEventListener('invalid', function (e) {
            tabList.forEach(function (tab) {
                var panel = panelFor(tab);
                if (panel && panel.hidden && panel.contains(e.target)) {
                    select(tab, false);
                    e.target.focus();
                }
            });
        }, true);

        tabList.forEach(function (tab, i) {
            tab.addEventListener('click', function () { select(tab, true); });
            tab.addEventListener('keydown', function (e) {
                var next = null;
                if (e.key === 'ArrowRight') next = tabList[(i + 1) % tabList.length];
                else if (e.key === 'ArrowLeft') next = tabList[(i - 1 + tabList.length) % tabList.length];
                else if (e.key === 'Home') next = tabList[0];
                else if (e.key === 'End') next = tabList[tabList.length - 1];
                if (next) { e.preventDefault(); select(next, true); }
            });
        });
    });
});
