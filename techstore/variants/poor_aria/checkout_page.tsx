"use client";

import { useState, useEffect } from "react";
import { isMutantActive } from "@/lib/mutants";

const STATES = ["California", "New York", "Texas", "Washington"];

export default function PoorAriaCheckoutPage() {
  const [step, setStep] = useState<1 | 2 | 3 | 4>(1);

  // Form Fields (stored identically to clean CheckoutPage, rendered as unlabelled editable divs)
  const [fullName, setFullName] = useState("Jane Doe");
  const [streetAddress, setStreetAddress] = useState("123 Research Way");
  const [city, setCity] = useState("Tech City");
  const [stateProv, setStateProv] = useState("California");
  const [postalCode, setPostalCode] = useState("94016");
  const [billingMatches, setBillingMatches] = useState(true);

  // Payment Fields
  const [cardName, setCardName] = useState("Jane Doe");
  const [cardNumber, setCardNumber] = useState("4111 2222 3333 4444");
  const [expDate, setExpDate] = useState("12/28");
  const [cvc, setCvc] = useState("123");

  // Summary & Submission
  const [summary, setSummary] = useState<any>({ subtotal: 0, discountAmount: 0, shipping: 10.0, total: 10.0 });
  const [orderResult, setOrderResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    try {
      const storedSummary = JSON.parse(localStorage.getItem("techstore_checkout_summary") || "{}");
      if (storedSummary.subtotal) {
        setSummary(storedSummary);
      } else {
        const cartItems = JSON.parse(localStorage.getItem("techstore_cart") || "[]");
        const sub = cartItems.reduce((acc: number, it: any) => acc + it.price * (it.qty || 1), 0);
        const ship = sub > 0 ? (sub > 100 ? 0.0 : 10.0) : 0.0;
        setSummary({ subtotal: sub, discountAmount: 0, shipping: ship, total: sub + ship });
      }
    } catch {
      // default summary
    }
  }, []);

  const handlePlaceOrder = async () => {
    setError(null);
    setLoading(true);

    try {
      const cartItems = JSON.parse(localStorage.getItem("techstore_cart") || "[]");
      const user = JSON.parse(localStorage.getItem("techstore_user") || '{"email": "testuser@example.com"}');

      const res = await fetch("/api/orders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          user_email: user.email,
          items: cartItems,
          subtotal: summary.subtotal,
          discount: summary.discountAmount,
          shipping: summary.shipping,
          total: summary.total,
        }),
      });

      const data = await res.json();
      if (!res.ok) {
        setError(data.error || "Failed to place order.");
        setLoading(false);
        return;
      }

      if (!isMutantActive("M10")) {
        localStorage.removeItem("techstore_cart");
        localStorage.removeItem("techstore_checkout_summary");
      }

      setOrderResult(data);
      setStep(4);
    } catch {
      setError("An unexpected network error occurred while placing order.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="max-w-3xl mx-auto space-y-8 py-6">
      <div className="border-b border-slate-800 pb-6">
        <div className="text-3xl font-bold tracking-tight text-white">Checkout</div>
        <div className="text-sm text-slate-400 mt-1">
          Complete shipping and payment details to finalize your research equipment purchase
        </div>
      </div>

      {/* Non-semantic div step bar */}
      <div className="flex items-center justify-between border border-slate-800 rounded-xl p-4 bg-slate-900">
        <div className={`flex items-center space-x-2 ${step >= 1 ? "text-cyan-400 font-bold" : "text-slate-500"}`}>
          <span className="w-6 h-6 rounded-full border border-current flex items-center justify-center text-xs">1</span>
          <span className="text-sm">Shipping Address</span>
        </div>
        <div className="h-px w-12 bg-slate-800"></div>
        <div className={`flex items-center space-x-2 ${step >= 2 ? "text-cyan-400 font-bold" : "text-slate-500"}`}>
          <span className="w-6 h-6 rounded-full border border-current flex items-center justify-center text-xs">2</span>
          <span className="text-sm">Payment Method</span>
        </div>
        <div className="h-px w-12 bg-slate-800"></div>
        <div className={`flex items-center space-x-2 ${step >= 3 ? "text-cyan-400 font-bold" : "text-slate-500"}`}>
          <span className="w-6 h-6 rounded-full border border-current flex items-center justify-center text-xs">3</span>
          <span className="text-sm">Review & Place Order</span>
        </div>
      </div>

      {error && (
        <div className="p-3.5 rounded-lg bg-rose-950/70 border border-rose-800 text-rose-200 text-sm">
          {error}
        </div>
      )}

      {step < 4 && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-8 items-start">
          <div className="lg:col-span-2 space-y-6">
            {step === 1 && (
              <div className="p-8 rounded-xl bg-slate-900 border border-slate-800 space-y-6">
                <div className="text-xl font-bold text-white">Shipping Address</div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="md:col-span-2 space-y-1.5">
                    <span className="block text-xs font-semibold text-slate-300">Full name</span>
                    <div
                      contentEditable
                      suppressContentEditableWarning
                      onInput={(e) => setFullName(e.currentTarget.textContent || "")}
                      className="w-full px-3.5 py-2.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-sm"
                    >
                      {fullName}
                    </div>
                  </div>

                  <div className="md:col-span-2 space-y-1.5">
                    <span className="block text-xs font-semibold text-slate-300">Street address</span>
                    <div
                      contentEditable
                      suppressContentEditableWarning
                      onInput={(e) => setStreetAddress(e.currentTarget.textContent || "")}
                      className="w-full px-3.5 py-2.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-sm"
                    >
                      {streetAddress}
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <span className="block text-xs font-semibold text-slate-300">City</span>
                    <div
                      contentEditable
                      suppressContentEditableWarning
                      onInput={(e) => setCity(e.currentTarget.textContent || "")}
                      className="w-full px-3.5 py-2.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-sm"
                    >
                      {city}
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <span className="block text-xs font-semibold text-slate-300">State / Province</span>
                    <div
                      onClick={() => {
                        const nextIdx = (STATES.indexOf(stateProv) + 1) % STATES.length;
                        setStateProv(STATES[nextIdx]);
                      }}
                      className="cursor-pointer w-full px-3.5 py-2.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-sm"
                    >
                      {stateProv}
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <span className="block text-xs font-semibold text-slate-300">Postal code</span>
                    <div
                      contentEditable
                      suppressContentEditableWarning
                      onInput={(e) => setPostalCode(e.currentTarget.textContent || "")}
                      className="w-full px-3.5 py-2.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-sm"
                    >
                      {postalCode}
                    </div>
                  </div>

                  <div className="md:col-span-2 pt-2 flex items-center space-x-2">
                    <div
                      onClick={() => setBillingMatches(!billingMatches)}
                      className="cursor-pointer w-4 h-4 rounded bg-slate-950 border border-slate-700 flex items-center justify-center text-xs text-cyan-400"
                    >
                      {billingMatches ? "x" : ""}
                    </div>
                    <span className="text-sm text-slate-300">Billing address matches shipping address</span>
                  </div>
                </div>

                <div
                  onClick={() => {
                    if (!isMutantActive("M07")) {
                      if (!streetAddress.trim() || !city.trim()) {
                        setError("Shipping address and city are required.");
                        return;
                      }
                    }
                    setError(null);
                    setStep(2);
                  }}
                  className="cursor-pointer text-center w-full py-3 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white font-bold text-sm transition-all"
                >
                  Continue to Payment
                </div>
              </div>
            )}

            {step === 2 && (
              <div className="p-8 rounded-xl bg-slate-900 border border-slate-800 space-y-6">
                <div className="text-xl font-bold text-white">Payment Method</div>

                <div className="space-y-4">
                  <div className="space-y-1.5">
                    <span className="block text-xs font-semibold text-slate-300">Cardholder name</span>
                    <div
                      contentEditable
                      suppressContentEditableWarning
                      onInput={(e) => setCardName(e.currentTarget.textContent || "")}
                      className="w-full px-3.5 py-2.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-sm"
                    >
                      {cardName}
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <span className="block text-xs font-semibold text-slate-300">Card number</span>
                    <div
                      contentEditable
                      suppressContentEditableWarning
                      onInput={(e) => setCardNumber(e.currentTarget.textContent || "")}
                      className="w-full px-3.5 py-2.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-sm"
                    >
                      {cardNumber}
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-4">
                    <div className="space-y-1.5">
                      <span className="block text-xs font-semibold text-slate-300">Expiration date</span>
                      <div
                        contentEditable
                        suppressContentEditableWarning
                        onInput={(e) => setExpDate(e.currentTarget.textContent || "")}
                        className="w-full px-3.5 py-2.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-sm"
                      >
                        {expDate}
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      <span className="block text-xs font-semibold text-slate-300">CVC</span>
                      <div
                        contentEditable
                        suppressContentEditableWarning
                        onInput={(e) => setCvc(e.currentTarget.textContent || "")}
                        className="w-full px-3.5 py-2.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-sm"
                      >
                        {cvc}
                      </div>
                    </div>
                  </div>
                </div>

                <div className="flex space-x-4 pt-2">
                  <div
                    onClick={() => setStep(1)}
                    className="cursor-pointer text-center w-1/3 py-3 rounded-lg bg-slate-800 hover:bg-slate-700 text-white font-medium text-sm border border-slate-700"
                  >
                    Back to Shipping
                  </div>
                  <div
                    onClick={() => {
                      if (!cardNumber.trim()) {
                        setError("Please fill out all required payment details.");
                        return;
                      }
                      setError(null);
                      setStep(3);
                    }}
                    className="cursor-pointer text-center w-2/3 py-3 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white font-bold text-sm transition-all"
                  >
                    Continue to Review
                  </div>
                </div>
              </div>
            )}

            {step === 3 && (
              <div className="p-8 rounded-xl bg-slate-900 border border-slate-800 space-y-6">
                <div className="text-xl font-bold text-white">Review & Place Order</div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-6 p-4 rounded-lg bg-slate-950 border border-slate-800 text-sm">
                  <div>
                    <span className="text-xs font-bold text-slate-400 uppercase tracking-wider block">Ship to:</span>
                    <div className="text-white font-medium mt-1">{fullName || "Research Lead"}</div>
                    <div className="text-slate-400">{streetAddress}, {city}, {stateProv} {postalCode}</div>
                  </div>
                  <div>
                    <span className="text-xs font-bold text-slate-400 uppercase tracking-wider block">Payment:</span>
                    <div className="text-white font-medium mt-1">Card ending in {cardNumber.slice(-4) || "4242"}</div>
                    <div className="text-slate-400">Exp: {expDate}</div>
                  </div>
                </div>

                <div className="flex space-x-4 pt-2">
                  <div
                    onClick={() => setStep(2)}
                    className="cursor-pointer text-center w-1/3 py-3 rounded-lg bg-slate-800 hover:bg-slate-700 text-white font-medium text-sm border border-slate-700"
                  >
                    Back to Payment
                  </div>
                  <div
                    onClick={() => {
                      if (!loading) {
                        void handlePlaceOrder();
                      }
                    }}
                    className="cursor-pointer text-center w-2/3 py-3 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white font-bold text-sm transition-all shadow-lg shadow-cyan-950"
                  >
                    {loading ? "Placing Order..." : "Place Order"}
                  </div>
                </div>
              </div>
            )}
          </div>

          <div className="p-6 rounded-xl bg-slate-900 border border-slate-800 space-y-4">
            <div className="text-lg font-bold text-white border-b border-slate-800 pb-3">Order Summary</div>

            <div className="space-y-2.5 text-sm">
              <div className="flex justify-between text-slate-300">
                <span>Subtotal:</span>
                <span className="font-semibold text-white">${summary.subtotal.toFixed(2)}</span>
              </div>
              {summary.discountAmount > 0 && (
                <div className="flex justify-between text-emerald-400">
                  <span>Discount:</span>
                  <span>-${summary.discountAmount.toFixed(2)}</span>
                </div>
              )}
              <div className="flex justify-between text-slate-300">
                <span>Shipping:</span>
                <span className="text-white font-semibold">
                  ${(isMutantActive("M08") ? 0.0 : summary.shipping).toFixed(2)}
                </span>
              </div>
              <div className="border-t border-slate-800 pt-3 flex justify-between text-base font-bold text-white">
                <span>Total:</span>
                <span className="text-cyan-400 font-bold">
                  ${(isMutantActive("M08")
                    ? Math.max(0, summary.subtotal - (summary.discountAmount || 0))
                    : summary.total
                  ).toFixed(2)}
                </span>
              </div>
            </div>
          </div>
        </div>
      )}

      {step === 4 && orderResult && (
        <div className="p-8 rounded-2xl bg-slate-900 border border-slate-800 text-center space-y-6">
          <div className="w-16 h-16 rounded-full bg-emerald-950 text-emerald-400 border border-emerald-800 flex items-center justify-center mx-auto text-2xl font-bold">
            OK
          </div>
          <div className="space-y-2">
            <div className="text-2xl font-bold text-white">Order Placed Successfully!</div>
            <div className="text-slate-400 text-sm">
              Thank you for your order. Your research equipment fulfillment is in progress.
            </div>
          </div>
          <div className="p-4 rounded-xl bg-slate-950 border border-slate-800 inline-block text-left text-sm space-y-1">
            <div className="text-slate-300">
              Order Reference: <span className="text-cyan-400 font-mono">{orderResult.order_id}</span>
            </div>
            <div className="text-slate-300">
              Initial Status: <span className="font-semibold text-emerald-400">{orderResult.status}</span>
            </div>
          </div>
          <div className="pt-4">
            <span
              onClick={() => {
                window.location.href = "/products";
              }}
              className="cursor-pointer px-6 py-2.5 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-sm font-semibold transition-all inline-block"
            >
              Continue Shopping
            </span>
          </div>
        </div>
      )}
    </div>
  );
}
