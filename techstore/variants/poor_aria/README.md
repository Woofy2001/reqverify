# Poor-ARIA TechStore Checkout Variant (Phase 10 Step 10.2)

This directory contains a deliberately accessibility-degraded variant of the Clean TechStore Checkout page (`techstore/src/app/checkout/page.tsx`) kept strictly isolated from the clean baseline SUT.

## Stripped Semantic Elements
- `<nav aria-label="Checkout steps">` -> unlabelled `<div>`
- `<label htmlFor=...>` + `<input aria-label=...>` -> `<span>` + unlabelled `<div contentEditable>`
- `<select aria-label="State / Province">` -> clickable `<div>` state cycler
- `<button aria-label="...">` -> clickable `<div onClick={...}>` with no `role="button"`
- `<Link aria-label="Continue Shopping">` -> clickable `<span>` redirect
- `role="alert"`, `role="status"`, `aria-label="Order Grand Total"` removed

## Running Live Against Poor-ARIA Checkout
1. Temporarily back up `techstore/src/app/checkout/page.tsx` and copy `checkout_page.tsx` into its place (or build a `techstore:poor_aria` Docker tag from a temporary build context).
2. Start TechStore and run:
   ```powershell
   .\.venv\Scripts\python.exe eval/experiments/poor_aria_study.py --url http://localhost:3000
   ```
3. Restore the original `techstore/src/app/checkout/page.tsx` immediately after measurement.
