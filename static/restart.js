// The page shown while the server restarts: go to the contacts once it answers.
(function () {
    'use strict';
    var status = document.getElementById('restart-status');
    var url = status.dataset.url;
    var giveUp = Date.now() + 60000;

    function check() {
        fetch(url, { cache: 'no-store' }).then(function (resp) {
            if (!resp.ok) { throw new Error('not ready'); }
            window.location.replace(url);
        }).catch(function () {
            if (Date.now() < giveUp) {
                setTimeout(check, 500);
                return;
            }
            status.textContent = 'The server has not come back. '
                + 'Start it again from the Contact List icon.';
        });
    }

    // The old server goes 0.4 seconds after sending this page; it must not answer.
    setTimeout(check, 1500);
}());
