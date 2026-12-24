"""Partner side: collect authenticated state changes. Never issue funds or trades."""

import hashlib
import hmac
import json
import math
import re
import sqlite3
from contextlib import closing
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler


def values(value):
    """Match PHP's recursive array walk and scalar casts, preserving JSON order."""
    if isinstance(value, (dict, list)):
        for child in value.values() if isinstance(value, dict) else value:
            yield from values(child)
    elif value is None or value is False:
        yield ''
    elif value is True:
        yield '1'
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError('Invalid number')
        mantissa, _, exponent = format(value, '.14G').partition('E')
        if exponent:
            if '.' not in mantissa:
                mantissa += '.0'
            mantissa += f'E{int(exponent):+d}'
        yield mantissa
    else:
        yield str(value)  # Keep strings such as "0.160" intact.


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate key')
    return obj


def verify(raw, key):
    message = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_keys)
    if not isinstance(message, dict):
        raise ValueError('Expected object')
    signature = message.pop('signature', None)
    if not isinstance(signature, str) or not re.fullmatch('[0-9a-f]{64}', signature):
        raise ValueError('Missing or malformed signature')
    signed = '|'.join([*values(message), key])
    if not hmac.compare_digest(hashlib.sha256(signed.encode()).hexdigest(), signature):
        raise ValueError('Invalid signature')
    return message


def event(kind, message, service, orders):
    # The sender signs values, not field names. Check the schema separately.
    if kind == 'buy':
        if list(message) != ['requestId', 'action', 'date', 'attempt', 'data']:
            raise ValueError('Unexpected buy envelope')
        data = message['data']
        if data['serviceId'] != service:
            raise ValueError('Wrong service')
        if message['action'] == 'test':
            return None
        if message['action'] != 'buy_transaction:status_changed':
            raise ValueError('Unexpected action')
        fields = ['serviceId', 'buyId', 'custom', 'itemId', 'status', 'steamOfferId',
                  'dealPrice', 'createdAt', 'updatedAt']
        if list(data)[:len(fields)] != fields:
            raise ValueError('Unexpected buy fields')
        txn, status = data['buyId'], data['status']
        if type(status) is not int or status not in range(-14, 4):
            raise ValueError('Unknown buy status')
        if data['itemId'] != 1457 or not 0 < Decimal(str(data['dealPrice'])) <= Decimal('0.20'):
            raise ValueError('Unexpected item or price')
    else:
        data = message
        fields = ['serviceId', 'minValue', 'tradedValue', 'steamId', 'transactionId',
                  'date', 'status', 'currency', 'ipnAttempt', 'isTest']
        fields.extend(name for name in ('custom', 'redirectUrl') if name in data)
        if list(data) != fields or any(isinstance(v, (dict, list)) for v in data.values()):
            raise ValueError('Unexpected deposit fields')
        if data['serviceId'] != service or data['isTest'] not in (0, 1):
            raise ValueError('Wrong service or test flag')
        txn, status = data['transactionId'], data['status']
        if data['isTest'] or status == 'test':
            return None
        if status not in ('generated', 'waiting', 'success', 'failure', 'reverted'):
            raise ValueError('Unknown deposit status')
        if data['currency'] != 'USD' or Decimal(str(data['minValue'])) != Decimal('2.37'):
            raise ValueError('Unexpected currency or minimum')
        if status == 'success':
            traded = Decimal(str(data['tradedValue']))
            if not traded.is_finite() or traded < Decimal('2.37'):
                raise ValueError('Invalid settlement')

    if orders[txn] != (kind, data['custom']):
        raise ValueError('Unrelated order')
    return kind, txn, str(status)


SCHEMA = '''CREATE TABLE events (
    kind TEXT NOT NULL, txn TEXT NOT NULL, status TEXT NOT NULL, payload BLOB NOT NULL,
    PRIMARY KEY (kind, txn, status)
)'''


class Collector(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            kind = {'/ipn/buy': 'buy', '/ipn/deposit': 'deposit'}[self.path]
            size = int(self.headers['Content-Length'])
            if not 0 < size <= 65536 or self.headers.get_content_type() != 'application/json':
                raise ValueError('Invalid body')
            raw = self.rfile.read(size)
            message = verify(raw, self.server.key)
            row = event(kind, message, self.server.service, self.server.orders)
            if row:
                with closing(sqlite3.connect(self.server.database)) as db, db:
                    db.execute('INSERT INTO events VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING',
                               (*row, raw))
        except (KeyError, ValueError, TypeError, InvalidOperation, RecursionError):
            self.send_error(400)
            return
        except sqlite3.Error:
            self.send_error(503)  # No acknowledgement if storage failed.
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain')
        self.end_headers()
        self.wfile.write(b'OK')

    def log_message(self, *args):
        pass
