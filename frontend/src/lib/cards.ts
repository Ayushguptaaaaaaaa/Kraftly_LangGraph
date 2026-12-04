/** Card checks done in the browser. The full number never leaves it: the server only gets brand + last 4. */
export type CardBrand = "VISA" | "MASTERCARD" | "RUPAY" | "AMEX" | "DINERS" | "OTHER";

export function digits(v: string): string {
  return v.replace(/\D/g, "");
}

export function cardBrand(num: string): CardBrand {
  const n = digits(num);
  if (/^4/.test(n)) return "VISA";
  if (/^(5[1-5]|2[2-7])/.test(n)) return "MASTERCARD";
  if (/^(60|65|81|82|508|353|356)/.test(n)) return "RUPAY";
  if (/^3[47]/.test(n)) return "AMEX";
  if (/^3(0[0-5]|[68])/.test(n)) return "DINERS";
  return "OTHER";
}

export function luhnOk(num: string): boolean {
  const n = digits(num);
  if (n.length < 12 || n.length > 19) return false;
  let sum = 0;
  for (let i = 0; i < n.length; i++) {
    let d = Number(n[n.length - 1 - i]);
    if (i % 2 === 1) {
      d *= 2;
      if (d > 9) d -= 9;
    }
    sum += d;
  }
  return sum % 10 === 0;
}

/** "1234567812345678" -> "1234 5678 1234 5678" (Amex: 4-6-5) */
export function formatCardNumber(v: string): string {
  const n = digits(v).slice(0, 19);
  if (cardBrand(n) === "AMEX") return [n.slice(0, 4), n.slice(4, 10), n.slice(10, 15)].filter(Boolean).join(" ");
  return n.replace(/(.{4})/g, "$1 ").trim();
}

export function formatExpiry(v: string): string {
  const n = digits(v).slice(0, 4);
  return n.length > 2 ? `${n.slice(0, 2)}/${n.slice(2)}` : n;
}

/** MM/YY not in the past */
export function expiryOk(v: string, now = new Date()): boolean {
  const m = /^(\d{2})\/(\d{2})$/.exec(v);
  if (!m) return false;
  const month = Number(m[1]);
  const year = 2000 + Number(m[2]);
  if (month < 1 || month > 12) return false;
  return year > now.getFullYear() || (year === now.getFullYear() && month >= now.getMonth() + 1);
}

export const UPI_ID_RE = /^[A-Za-z0-9.\-_]{2,256}@[A-Za-z][A-Za-z0-9]{1,63}$/;
