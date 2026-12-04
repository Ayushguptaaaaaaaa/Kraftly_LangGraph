/** Short, plain help for each page and the questions shop owners ask most. Shown in the Help panel (? at the top). */

export type HelpTopic = { q: string; a: string };

const PAGES: { match: (path: string) => boolean; title: string; tips: string[] }[] = [
  {
    match: (p) => p === "/app" || p === "/app/",
    title: "Dashboard",
    tips: [
      "The numbers are for the period at the top (today, a month, a quarter or the financial year). Change it there and every page follows.",
      "Click a card (sales, profit, needs attention) to open the report behind it.",
      "Finish the setup steps once: shop details, categories, designs, a dealer, your first bill.",
    ],
  },
  {
    match: (p) => p.startsWith("/app/inventory") || p.startsWith("/app/designs"),
    title: "Inventory",
    tips: [
      "Categories hold your designs; each design has a label (like ER-1012) printed on the tag.",
      "Add many designs at once with Add designs, or import them from Excel (download the template first).",
      "A design's page shows its item statement: opening stock, every entry with the running balance, and closing stock for the period at the top.",
    ],
  },
  {
    match: (p) => p.startsWith("/app/stock"),
    title: "Stock",
    tips: [
      "Record: sell or receive stock by typing a label. Alt+O switches to selling, Alt+I to receiving.",
      "History lists every entry in the period. Made a mistake? Undo the entry; nothing is deleted.",
      "By period shows opening, received, sold and closing for every design, with profit.",
    ],
  },
  {
    match: (p) => p.startsWith("/app/sales"),
    title: "Sales and bills",
    tips: [
      "New bill: pick the customer (or leave it as walk-in), type labels, and the PDF is ready at once.",
      "The bill list follows the period at the top. Pick other dates next to the search box for one-off checks.",
      "Cancel a wrong bill from its page: the stock comes back and the bill stays, marked cancelled.",
    ],
  },
  {
    match: (p) => p.startsWith("/app/parties"),
    title: "Parties",
    tips: [
      "Customers and dealers in one place. Click anyone to see their statement for the period at the top.",
      "Each statement can be downloaded as Excel to share or file.",
      "Customers are added by themselves when you make a bill; add dealers here.",
    ],
  },
  {
    match: (p) => p.startsWith("/app/purchase-plans"),
    title: "Purchases",
    tips: [
      "The purchase plan suggests what to buy, based on what sells. Change any quantity, then approve it.",
      "When the goods arrive, Mark as received adds them to stock with the dealer and cost.",
    ],
  },
  {
    match: (p) => p.startsWith("/app/insights"),
    title: "AI insights",
    tips: [
      "Your AI accountant reads your stock and sales for the period at the top and writes a short report.",
      "Every figure it gives comes from your own data; it cannot change anything in your shop.",
      "Ask questions in the chat, e.g. \"Which earrings should I reorder?\"",
    ],
  },
  {
    match: (p) => p.startsWith("/app/reports"),
    title: "Reports",
    tips: [
      "Every report is listed here, including the ones on other pages (bill register, stock summary, statements).",
      "Reports use the period at the top. Compare periods lets you pick two.",
      "Most tables have a table / chart switch and an Excel download.",
    ],
  },
  {
    match: (p) => p.startsWith("/app/settings"),
    title: "Settings",
    tips: [
      "Shop details here are printed on your bills.",
      "Invite staff as Admin: they can record stock and bills, but not change settings or approve purchases.",
    ],
  },
];

export const FAQ: HelpTopic[] = [
  { q: "How do I change the period?", a: "Use the Day / Month / Quarter / Year picker at the top of the page (Year is the financial year, April to March). Every page that shows numbers uses it, so you set it once." },
  { q: "How do I make a bill?", a: "Press the New bill button on Sales (or the round button at the bottom on a phone). Type the labels, check the prices and save. The PDF is ready at once." },
  { q: "I entered something wrong. How do I fix it?", a: "Stock entries can be undone from Stock → History or the design's page. A wrong bill can be cancelled from its page. Nothing is deleted, so your records stay complete." },
  { q: "Where is a customer's or dealer's statement?", a: "Open Parties and click the name. The statement covers the period at the top; Excel downloads it." },
  { q: "Where is one design's full history?", a: "Open the design (search its label with / or Ctrl+K). Its item statement shows the opening stock, every entry with the running balance, and the closing stock." },
  { q: "Can I use Kraftly on my phone?", a: "Yes. Open it in Chrome on your phone and choose Install app (or Add to Home screen). It opens like an app." },
  { q: "Is my data safe?", a: "Each shop's data is kept apart from every other shop's. Customer names are hidden from the AI service, and you can export everything to Excel at any time." },
];

export function pageHelp(pathname: string) {
  return PAGES.find((p) => p.match(pathname)) ?? null;
}
