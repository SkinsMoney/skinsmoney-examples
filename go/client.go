package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"time"
)

type client struct {
	base string
	http *http.Client
}

type rejection string

func (r rejection) Error() string { return string(r) }

func (c client) api(path string, body map[string]any, expected int, data any) error {
	method := "GET"
	var buf bytes.Buffer
	if body != nil {
		method = "POST"
		if err := json.NewEncoder(&buf).Encode(body); err != nil {
			return err
		}
	}
	req, err := http.NewRequest(method, c.base+path, &buf)
	if err != nil {
		return errors.New("invalid request")
	}
	req.Header.Set("Authorization", "Bearer local-token")
	req.Header.Set("Accept", "application/json")
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.http.Do(req)
	if err != nil {
		return errors.New("API connection failed")
	}
	defer resp.Body.Close()
	var result struct {
		Success *bool
		Code    string
		Data    json.RawMessage
	}
	if err := json.NewDecoder(resp.Body).Decode(&result); err != nil {
		return err
	}
	if result.Success != nil && !*result.Success && (resp.StatusCode == 400 || resp.StatusCode == 422) {
		return rejection(result.Code)
	}
	if resp.StatusCode != expected || result.Success == nil || !*result.Success {
		return fmt.Errorf("unexpected API response: HTTP %d", resp.StatusCode)
	}
	return json.Unmarshal(result.Data, data)
}

func (c client) deposit(service string) error {
	path := "/" + service + "/deposits"
	var order struct{ ID, URL string }
	err := c.api(path, map[string]any{
		"minValue": 2.37, "currencyCode": "USD", "custom": "deposit",
		"redirectUrl": "https://merchant.example/return",
	}, 201, &order)
	if err != nil {
		return err
	}
	fmt.Println("order deposit", order.ID)
	fmt.Println("checkout:", order.URL) // Hand this to the browser. It is not a receipt.
	digest := sha256.Sum256([]byte(order.ID + "|" + service + "|local-key"))
	for i := 0; i < 3; i++ {
		var info struct {
			ID, Custom, Status string
			TestMode           *int        `json:"test_mode"`
			EndValue           json.Number `json:"end_value"`
			Currency           struct{ Code string }
		}
		if err := c.api(fmt.Sprintf("%s/%s?signature=%x", path, order.ID, digest), nil, 200, &info); err != nil {
			return err
		}
		if info.ID != order.ID || info.Custom != "deposit" {
			return errors.New("unrelated deposit")
		}
		if info.Status == "success" && info.TestMode != nil && *info.TestMode == 0 && info.Currency.Code == "USD" {
			fmt.Println("deposit: success", info.EndValue, "USD")
			return nil
		}
		fmt.Println("deposit: unpaid")
		if info.Status != "generated" && info.Status != "waiting" {
			break
		}
	}
	return nil
}

func (c client) withdraw(service, custom string) error {
	path := "/" + service + "/buys"
	query := url.Values{"filter[max_price]": {"0.20"}}
	var listing struct{ Items []struct{ ID int64 } }
	if err := c.api(path+"/for-sale?"+query.Encode(), nil, 200, &listing); err != nil {
		return err
	}
	if len(listing.Items) == 0 {
		return errors.New("no matching item")
	}
	tradeURL := "https://steamcommunity.com/tradeoffer/new/?partner=0&token=EXAMPLE0"
	if custom == "bad-url" {
		tradeURL = "invalid"
	}
	var order struct{ BuyID string }
	err := c.api(path, map[string]any{
		"itemId": listing.Items[0].ID, "maxPrice": 0.20, "custom": custom, "tradeUrl": tradeURL,
	}, 200, &order)
	if err == rejection("INVALID_TRADE_URL") || err == rejection("SKIN_UNAVAILABLE") {
		fmt.Println(custom+":", err)
		return nil
	}
	if err != nil {
		return err
	}
	fmt.Println("order", custom, order.BuyID)
	delivered := false
	for i := 0; i < 6; i++ {
		var buy struct {
			ID       string
			Status   int
			CustomID string `json:"custom_id"`
			ItemID   int64  `json:"item_id"`
		}
		if err := c.api(path+"/"+order.BuyID, nil, 200, &buy); err != nil {
			return err
		}
		if buy.ID != order.BuyID || buy.CustomID != custom || buy.ItemID != listing.Items[0].ID {
			return errors.New("unrelated purchase")
		}
		switch buy.Status {
		case 0, 1, 3:
			fmt.Println(custom + ": pending")
		case 2:
			if delivered {
				return nil
			}
			fmt.Println(custom + ": delivered")
			delivered = true // One later reconciliation read in the sandbox.
		default:
			label := map[int]string{-6: "declined", -13: "seller reversal", -14: "buyer reversal"}[buy.Status]
			if label == "" {
				label = "review"
			}
			fmt.Println(custom+":", label)
			return nil
		}
	}
	return nil
}

func main() {
	port, err := strconv.Atoi(os.Args[1])
	if err != nil {
		log.Fatal(err)
	}
	c := client{fmt.Sprintf("http://127.0.0.1:%d/v1/services", port), &http.Client{
		Timeout:       5 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}
	var account struct {
		Services []struct {
			ID        string
			NextSteps []json.RawMessage
		}
	}
	if err := c.api("", nil, 200, &account); err != nil {
		log.Fatal(err)
	}
	if len(account.Services) != 1 || len(account.Services[0].NextSteps) != 0 {
		log.Fatal("service not ready")
	}
	service := account.Services[0].ID
	if err := c.deposit(service); err != nil {
		log.Fatal(err)
	}
	for _, custom := range []string{"success", "bad-url", "unavailable", "decline", "reversal", "buyer-reversal"} {
		if err := c.withdraw(service, custom); err != nil {
			log.Fatal(err)
		}
	}
}
