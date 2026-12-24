import hashlib
import json
import sys
from http.client import HTTPConnection
from urllib.parse import urlencode


def api(path, body=None, expected=200):
    connection = HTTPConnection('127.0.0.1', int(sys.argv[1]), timeout=5)
    try:
        connection.request('GET' if body is None else 'POST', '/v1/services' + path,
                           None if body is None else json.dumps(body), {
                               'Authorization': 'Bearer local-token',
                               'Accept': 'application/json', 'Content-Type': 'application/json',
                           })
        response = connection.getresponse()
        result = json.load(response)
    finally:
        connection.close()
    if response.status != expected or result['success'] is not True:
        if response.status in (400, 422) and result['success'] is False:
            raise ValueError(result.get('code'))
        raise RuntimeError(f'Unexpected API response: HTTP {response.status}')
    return result['data']


def deposit(service):
    path = f'/{service}/deposits'
    order = api(path, {'minValue': 2.37, 'currencyCode': 'USD', 'custom': 'deposit',
                       'redirectUrl': 'https://merchant.example/return'}, expected=201)
    print('order', 'deposit', order['id'])
    print('checkout:', order['url'])  # Hand this to the browser. It is not a receipt.
    digest = hashlib.sha256(f"{order['id']}|{service}|local-key".encode()).hexdigest()
    for _ in range(3):
        info = api(f"{path}/{order['id']}?signature={digest}")
        if info['id'] != order['id'] or info['custom'] != 'deposit':
            raise RuntimeError('Unrelated deposit')
        if info['status'] == 'success' and info['test_mode'] == 0 and info['currency']['code'] == 'USD':
            print('deposit: success', info['end_value'], 'USD')
            return
        print('deposit: unpaid')
        if info['status'] not in ('generated', 'waiting'):
            return


def withdraw(service, custom):
    path = f'/{service}/buys'
    query = urlencode({'filter[max_price]': '0.20'})
    items = api(f'{path}/for-sale?{query}')['items']
    if not items:
        raise RuntimeError('No matching item')
    item = items[0]
    trade_url = 'https://steamcommunity.com/tradeoffer/new/?partner=0&token=EXAMPLE0'
    try:
        order = api(path, {'itemId': item['id'], 'maxPrice': 0.20, 'custom': custom,
                           'tradeUrl': 'invalid' if custom == 'bad-url' else trade_url})
    except ValueError as error:
        if str(error) not in ('INVALID_TRADE_URL', 'SKIN_UNAVAILABLE'):
            raise
        print(f'{custom}:', error)
        return
    print('order', custom, order['buyId'])
    delivered = False
    for _ in range(6):
        buy = api(f"{path}/{order['buyId']}")
        if buy['id'] != order['buyId'] or buy['custom_id'] != custom or buy['item_id'] != item['id']:
            raise RuntimeError('Unrelated purchase')
        status = buy['status']
        if status in (0, 1, 3):
            print(f'{custom}: pending')
        elif status == 2 and not delivered:
            print(f'{custom}: delivered')
            delivered = True  # One later reconciliation read in the sandbox.
        else:
            if status != 2:
                label = {-6: 'declined', -13: 'seller reversal', -14: 'buyer reversal'}
                print(f'{custom}:', label.get(status, 'review'))
            return


if __name__ == '__main__':
    service, = api('')['services']
    if service['nextSteps']:
        raise RuntimeError('Service not ready')
    deposit(service['id'])
    for case in ('success', 'bad-url', 'unavailable', 'decline', 'reversal', 'buyer-reversal'):
        withdraw(service['id'], case)
