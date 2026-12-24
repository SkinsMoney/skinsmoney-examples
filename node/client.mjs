import { createHash } from 'node:crypto'

const port = Number(process.argv[2])
const base = `http://127.0.0.1:${port}/v1/services`

async function api(path, body, expected = 200) {
  const response = await fetch(base + path, {
    method: body ? 'POST' : 'GET',
    headers: {
      Authorization: 'Bearer local-token',
      Accept: 'application/json',
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(body),
    redirect: 'error',
    signal: AbortSignal.timeout(5000),
  })
  const result = await response.json()
  if (response.status !== expected || result.success !== true) {
    const error = new Error(`Unexpected API response: HTTP ${response.status}`)
    if ([400, 422].includes(response.status) && result.success === false) error.code = result.code
    throw error
  }
  return result.data
}

async function deposit(service) {
  const path = `/${service}/deposits`
  const order = await api(path, {
    minValue: 2.37, currencyCode: 'USD', custom: 'deposit',
    redirectUrl: 'https://merchant.example/return',
  }, 201)
  console.log('order', 'deposit', order.id)
  console.log('checkout:', order.url) // Hand this to the browser. It is not a receipt.
  const digest = createHash('sha256').update(`${order.id}|${service}|local-key`).digest('hex')
  for (let i = 0; i < 3; i++) {
    const info = await api(`${path}/${order.id}?signature=${digest}`)
    if (info.id !== order.id || info.custom !== 'deposit') throw new Error('Unrelated deposit')
    if (info.status === 'success' && [0, false].includes(info.test_mode) && info.currency.code === 'USD') {
      console.log('deposit: success', info.end_value, 'USD')
      return
    }
    console.log('deposit: unpaid')
    if (!['generated', 'waiting'].includes(info.status)) return
  }
}

async function withdraw(service, custom) {
  const path = `/${service}/buys`
  const query = new URLSearchParams({ 'filter[max_price]': '0.20' })
  const { items } = await api(`${path}/for-sale?${query}`)
  if (!items.length) throw new Error('No matching item')
  const tradeUrl = 'https://steamcommunity.com/tradeoffer/new/?partner=0&token=EXAMPLE0'
  let order
  try {
    order = await api(path, {
      itemId: items[0].id, maxPrice: 0.20, custom,
      tradeUrl: custom === 'bad-url' ? 'invalid' : tradeUrl,
    })
  } catch (error) {
    if (!['INVALID_TRADE_URL', 'SKIN_UNAVAILABLE'].includes(error.code)) throw error
    console.log(`${custom}:`, error.code)
    return
  }
  console.log('order', custom, order.buyId)
  let delivered = false
  for (let i = 0; i < 6; i++) {
    const buy = await api(`${path}/${order.buyId}`)
    if (buy.id !== order.buyId || buy.custom_id !== custom || buy.item_id !== items[0].id) {
      throw new Error('Unrelated purchase')
    }
    if ([0, 1, 3].includes(buy.status)) {
      console.log(`${custom}: pending`)
    } else if (buy.status === 2 && !delivered) {
      console.log(`${custom}: delivered`)
      delivered = true // One later reconciliation read in the sandbox.
    } else {
      const labels = { '-6': 'declined', '-13': 'seller reversal', '-14': 'buyer reversal' }
      if (buy.status !== 2) console.log(`${custom}:`, labels[buy.status] ?? 'review')
      return
    }
  }
}

const { services } = await api('')
if (services.length !== 1 || services[0].nextSteps.length) throw new Error('Service not ready')
await deposit(services[0].id)
for (const custom of ['success', 'bad-url', 'unavailable', 'decline', 'reversal', 'buyer-reversal']) {
  await withdraw(services[0].id, custom)
}
