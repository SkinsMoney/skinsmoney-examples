<?php

declare(strict_types=1);

function api(string $path, ?array $body = null, int $expected = 200): array
{
    $url = 'http://127.0.0.1:'.(int) $_SERVER['argv'][1].'/v1/services'.$path;
    $context = stream_context_create(['http' => [
        'method' => $body === null ? 'GET' : 'POST',
        'header' => ['Authorization: Bearer local-token', 'Accept: application/json', 'Content-Type: application/json'],
        'content' => $body === null ? '' : json_encode($body, JSON_THROW_ON_ERROR),
        'timeout' => 5, 'ignore_errors' => true, 'follow_location' => 0,
    ]]);
    $raw = @file_get_contents($url, false, $context);
    if ($raw === false) {
        throw new RuntimeException('API connection failed');
    }
    $headers = function_exists('http_get_last_response_headers') ? http_get_last_response_headers() : $http_response_header;
    $status = (int) explode(' ', $headers[0])[1];
    $result = json_decode($raw, true, flags: JSON_THROW_ON_ERROR | JSON_BIGINT_AS_STRING);
    if ($status !== $expected || $result['success'] !== true) {
        if (in_array($status, [400, 422], true) && $result['success'] === false) {
            throw new DomainException($result['code'] ?? 'Request rejected');
        }
        throw new RuntimeException("Unexpected API response: HTTP $status");
    }

    return $result['data'];
}

function deposit(string $service): void
{
    $path = "/$service/deposits";
    $order = api($path, [
        'minValue' => 2.37, 'currencyCode' => 'USD', 'custom' => 'deposit',
        'redirectUrl' => 'https://merchant.example/return',
    ], 201);
    echo "order deposit {$order['id']}\n";
    echo "checkout: {$order['url']}\n"; // Hand this to the browser. It is not a receipt.
    $digest = hash('sha256', "{$order['id']}|$service|local-key");
    for ($i = 0; $i < 3; $i++) {
        $info = api("$path/{$order['id']}?signature=$digest");
        if ($info['id'] !== $order['id'] || $info['custom'] !== 'deposit') {
            throw new RuntimeException('Unrelated deposit');
        }
        if ($info['status'] === 'success' && in_array($info['test_mode'], [0, false], true) && $info['currency']['code'] === 'USD') {
            echo "deposit: success {$info['end_value']} USD\n";
            return;
        }
        echo "deposit: unpaid\n";
        if (!in_array($info['status'], ['generated', 'waiting'], true)) {
            return;
        }
    }
}

function withdraw(string $service, string $custom): void
{
    $path = "/$service/buys";
    $query = http_build_query(['filter[max_price]' => '0.20']);
    $item = api("$path/for-sale?$query")['items'][0] ?? throw new RuntimeException('No matching item');
    $tradeUrl = 'https://steamcommunity.com/tradeoffer/new/?partner=0&token=EXAMPLE0';
    try {
        $order = api($path, [
            'itemId' => $item['id'], 'maxPrice' => 0.20, 'custom' => $custom,
            'tradeUrl' => $custom === 'bad-url' ? 'invalid' : $tradeUrl,
        ]);
    } catch (DomainException $error) {
        if (!in_array($error->getMessage(), ['INVALID_TRADE_URL', 'SKIN_UNAVAILABLE'], true)) {
            throw $error;
        }
        echo "$custom: {$error->getMessage()}\n";
        return;
    }
    echo "order $custom {$order['buyId']}\n";
    $delivered = false;
    for ($i = 0; $i < 6; $i++) {
        $buy = api("$path/{$order['buyId']}");
        if ($buy['id'] !== $order['buyId'] || $buy['custom_id'] !== $custom || $buy['item_id'] !== $item['id']) {
            throw new RuntimeException('Unrelated purchase');
        }
        $status = $buy['status'];
        if (in_array($status, [0, 1, 3], true)) {
            echo "$custom: pending\n";
        } elseif ($status === 2 && !$delivered) {
            echo "$custom: delivered\n";
            $delivered = true; // One later reconciliation read in the sandbox.
        } else {
            $label = match ($status) {
                -6 => 'declined', -13 => 'seller reversal', -14 => 'buyer reversal', default => 'review',
            };
            if ($status !== 2) {
                echo "$custom: $label\n";
            }
            return;
        }
    }
}

$services = api('')['services'];
if (count($services) !== 1 || $services[0]['nextSteps'] !== []) {
    throw new RuntimeException('Service not ready');
}
deposit($services[0]['id']);
foreach (['success', 'bad-url', 'unavailable', 'decline', 'reversal', 'buyer-reversal'] as $custom) {
    withdraw($services[0]['id'], $custom);
}
