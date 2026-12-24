"""Loopback-only partner API fixtures and end-to-end checks for the four clients."""

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from collector import Collector, SCHEMA

CLIENTS = {
    'python': [sys.executable, '-IB', 'python/client.py'],
    'node': ['node', 'node/client.mjs'],
    'php': ['php', 'php/client.php'],
    'go': ['go', 'run', 'go/client.go'],
}
SERVICE = '00000000-0000-4000-8000-000000000001'
KEY = 'local-key'
BASE = f'/v1/services/{SERVICE}'
DATE = '2026-01-01T12:00:00+00:00'
STEAM_ID = '76561197960265728'
OFFER = '9007199254740993'
RETURN = 'https://merchant.example/return'
TRADE = 'https://steamcommunity.com/tradeoffer/new/?partner=0&token=EXAMPLE0'
STATES = {
    'deposit': ['generated', 'waiting', 'success'],
    'success': [0, 3, 1, 2, 2],
    'decline': [0, 3, 1, -6],
    'reversal': [0, 3, 1, 2, -13],
    'buyer-reversal': [0, 3, 1, 2, -14],
}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class FixtureAPI(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never log signed query strings.

    def reply(self, data, status=200, code=None):
        if status >= 400:
            result = dict(success=False, type='error', code=code, data=data,
                          message='validation error' if status == 422 else 'error',
                          feedback_url='https://api.skinsmoney.gg/v1/feedback')
        else:
            result = dict(success=True, type='response', data=data)
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())

    def authorized(self):
        if self.headers.get('Authorization') != 'Bearer local-token':
            self.reply({}, 401)
            return False
        return True

    def do_POST(self):
        if not self.authorized():
            return
        size = int(self.headers.get('Content-Length', 0))
        if not 0 < size < 4096 or self.headers.get_content_type() != 'application/json':
            return self.reply({}, 400)
        body = json.loads(self.rfile.read(size))
        custom = body.get('custom')
        if custom in self.server.ids:
            return self.reply({'custom': ['Already used']}, 422)
        txn = str(uuid4())
        if self.path == BASE + '/deposits':
            if body != dict(minValue=2.37, currencyCode='USD', custom='deposit', redirectUrl=RETURN):
                return self.reply({}, 422)
            self.server.ids[custom] = txn
            return self.reply(dict(id=txn, url=f'https://checkout.example/deposit/{txn}'), 201)
        if self.path != BASE + '/buys':
            return self.reply({}, 404)
        if body.get('itemId') != 1457 or 'itemName' in body or body.get('maxPrice') != 0.20:
            return self.reply({}, 422)
        if body.get('tradeUrl') != TRADE:
            return self.reply({'tradeUrl': ['Invalid Trade URL']}, 422, 'INVALID_TRADE_URL')
        if custom == 'unavailable':
            return self.reply({'code': 'SKIN_UNAVAILABLE'}, 400, 'SKIN_UNAVAILABLE')
        if custom not in STATES or custom == 'deposit':
            return self.reply({}, 422)
        self.server.ids[custom] = txn
        self.reply(dict(buyId=txn, steamOfferId=OFFER, buyPrice=0.16))

    def do_GET(self):
        if not self.authorized():
            return
        path, query = urlsplit(self.path).path, parse_qs(urlsplit(self.path).query)
        if path == '/v1/services':
            enabled = dict(enabled=True, ipnUrlSet=True)
            return self.reply(dict(requestIp='127.0.0.1', services=[dict(
                id=SERVICE, name='Local', url='https://merchant.example', status='active',
                testMode=False, deposits=enabled, buys=enabled, nextSteps=[])]))
        if path == BASE + '/buys/for-sale' and query == {'filter[max_price]': ['0.20']}:
            return self.reply(dict(items=[dict(id=1457, assetId='9007199254740995',
                                               name='Local fixture', price=0.16)]))
        for custom, txn in self.server.ids.items():
            deposit = custom == 'deposit'
            if path != BASE + ('/deposits/' if deposit else '/buys/') + txn:
                continue
            if deposit and query != {'signature': [digest(f'{txn}|{SERVICE}|{KEY}')]}:
                return self.reply({}, 403)
            # Each read advances the fixture clock. Real GETs don't cause state changes.
            history = self.server.history.setdefault(custom, [])
            states = STATES[custom]
            status = states[min(len(history), len(states) - 1)]
            history.append(status)
            if deposit:
                return self.reply(dict(id=txn, custom=custom, status=status, min_value='2.37',
                                       end_value='2.85' if status == 'success' else None,
                                       test_mode=0, currency=dict(code='USD'), service_id=1,
                                       redirect_url=RETURN, steam_id=STEAM_ID))
            buy = dict(id=txn, custom_id=custom, status=status, item_id=1457,
                       steam_offer_id=OFFER, deal_price='0.160', created_at=DATE, updated_at=DATE)
            if status == -13:
                buy.update(revertedAmount='0.160', reverted_amount='0.160')
            return self.reply(buy)
        self.reply({}, 404)


@contextmanager
def running(handler, **config):
    with HTTPServer(('127.0.0.1', 0), handler) as server:
        for name, value in config.items():
            setattr(server, name, value)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def run_client(language):
    ids, history = {}, {}
    print(f'\n[{language}]', flush=True)
    with running(FixtureAPI, ids=ids, history=history) as port:
        result = subprocess.run([*CLIENTS[language], str(port)], check=True,
                                stdout=subprocess.PIPE, text=True, timeout=120)
    print(result.stdout, end='')
    assert history == STATES, history
    lines = result.stdout.splitlines()
    assert f"checkout: https://checkout.example/deposit/{ids['deposit']}" in lines
    orders = {}
    for line in lines:
        if line.startswith('order '):
            _, custom, txn = line.split()
            assert ids[custom] == txn
            orders[txn] = ('deposit' if custom == 'deposit' else 'buy', custom)
    assert len(orders) == len(ids)
    pending = ['pending'] * 3
    for case, expected in {
        'deposit': ['unpaid', 'unpaid', 'success 2.85 USD'],
        'success': pending + ['delivered'],
        'bad-url': ['INVALID_TRADE_URL'],
        'unavailable': ['SKIN_UNAVAILABLE'],
        'decline': pending + ['declined'],
        'reversal': pending + ['delivered', 'seller reversal'],
        'buyer-reversal': pending + ['delivered', 'buyer reversal'],
    }.items():
        actual = [line.split(': ', 1)[1] for line in lines if line.startswith(case + ': ')]
        assert actual == expected, (case, actual, expected)
    return ids, orders


# Sign explicit sender strings, independently of the collector's recursive verifier.
def deposit_ipn(txn, attempt=1, key=KEY, test=0):
    message = dict(serviceId=SERVICE, minValue='2.37', tradedValue='2.85', steamId=STEAM_ID,
                   transactionId=txn, date=DATE, status='success', currency='USD',
                   ipnAttempt=attempt, isTest=test, custom='deposit', redirectUrl=RETURN)
    message['signature'] = digest(f'{SERVICE}|2.37|2.85|{STEAM_ID}|{txn}|{DATE}|success|USD|'
                                  f'{attempt}|{test}|deposit|{RETURN}|{key}')
    return message


def buy_ipn(txn, custom, status, attempt=1):
    request = f'01KDVDNA00{uuid4().hex[:16].upper()}'
    action = 'buy_transaction:status_changed'
    offer = None if status == 3 else OFFER
    data = dict(serviceId=SERVICE, buyId=txn, custom=custom, itemId=1457, status=status,
                steamOfferId=offer, dealPrice='0.160', createdAt=DATE, updatedAt=DATE)
    signed = (f'{request}|{action}|{DATE}|{attempt}|{SERVICE}|{txn}|{custom}|1457|'
              f'{status}|{offer or ""}|0.160|{DATE}|{DATE}')
    if status == -13:
        data.update(revertedAmount='0.160', reverted_amount='0.160')
        signed += '|0.160|0.160'
    return dict(requestId=request, action=action, date=DATE, attempt=attempt, data=data,
                signature=digest(f'{signed}|{KEY}'))


def post(port, kind, payload, expected=200):
    with closing(HTTPConnection('127.0.0.1', port, timeout=5)) as http:
        http.request('POST', '/ipn/' + kind, json.dumps(payload), {'Content-Type': 'application/json'})
        response = http.getresponse()
        assert response.status == expected, (kind, response.status, expected)
        if expected == 200:
            assert response.read() == b'OK'


def check_ipns(port, db, ids):
    txn = ids['deposit']
    deposit = deposit_ipn(txn)
    post(port, 'deposit', deposit, 503)  # No inbox yet: the sender must retry.
    db.execute(SCHEMA)
    post(port, 'deposit', {**deposit, 'tradedValue': '3.85'}, 400)
    post(port, 'deposit', deposit_ipn(txn, key='wrong-key'), 400)
    post(port, 'deposit', {k: v for k, v in deposit.items() if k != 'signature'}, 400)
    post(port, 'deposit', {'signature': 'not-a-digest'}, 400)
    post(port, 'deposit', deposit_ipn(txn, test=1))
    post(port, 'deposit', dict(serviceId=SERVICE, minValue=0, tradedValue=0, steamId='0',
                               transactionId='test-1', date=DATE, status='test', currency='USD',
                               ipnAttempt=1, isTest=True,
                               signature=digest(f'{SERVICE}|0|0|0|test-1|{DATE}|test|USD|1|1|{KEY}')))
    post(port, 'buy', dict(requestId='sample', action='test', date=DATE, attempt=1,
                           data=dict(serviceId=SERVICE, buyId='test-2', message='Test IPN'),
                           signature=digest(f'sample|test|{DATE}|1|{SERVICE}|test-2|Test IPN|{KEY}')))
    forged = buy_ipn(ids['reversal'], 'reversal', -13)
    forged['data']['reverted_amount'] = '0.16'
    post(port, 'buy', forged, 400)
    post(port, 'buy', buy_ipn(ids['decline'], 'success', 2), 400)
    assert db.execute('SELECT count(*) FROM events').fetchone() == (0,)

    post(port, 'deposit', deposit)
    assert db.execute('SELECT txn FROM events').fetchall() == [(txn,)]
    post(port, 'deposit', deposit_ipn(txn, attempt=2))
    expected = [('deposit', txn, 'success')]
    for custom in ('success', 'decline', 'reversal', 'buyer-reversal'):
        txn = ids[custom]
        for status in dict.fromkeys(STATES[custom]):
            post(port, 'buy', buy_ipn(txn, custom, status))
            expected.append(('buy', txn, str(status)))
        # A late retry gets a new request ID. It must not duplicate or undo delivery.
        post(port, 'buy', buy_ipn(txn, custom, -6 if custom == 'decline' else 2, attempt=2))
    assert db.execute('SELECT kind, txn, status FROM events ORDER BY rowid').fetchall() == expected
    print(f'IPNs: {len(expected)} unique transitions. Tampering rejected, retries deduplicated, test events ignored.')


if __name__ == '__main__':
    languages = sys.argv[1:] or list(CLIENTS)
    if not set(languages) <= CLIENTS.keys():
        sys.exit('Usage: bash test.sh [python|node|php|go]')
    for language in languages:
        ids, orders = run_client(language)
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'inbox.sqlite'
            with closing(sqlite3.connect(database)) as db:
                with running(Collector, database=database, key=KEY, service=SERVICE, orders=orders) as port:
                    check_ipns(port, db, ids)
