import { send, type AppName, type Reply, type Room } from "./api";
import type { IconName } from "./Icon";

export type Line = { method: string; path: string; status: number | string; note: string; bad?: boolean };
export type Outcome = { tone: "leak" | "stopped" | "fine"; title: string; text: string };
export type Call = (method: string, path: string, body?: unknown) => Promise<Reply>;
export type Kit = { call: Call; as: (username: string) => Promise<Call>; log: (line: Line) => void; mine: number[]; room: Room };
export type Script = { name: string; about: string; icon: IconName; honest?: boolean; run: (kit: Kit) => Promise<Outcome> };
export type DemoApp = {
  name: AppName;
  title: string;
  place: string;
  icon: IconName;
  lead: string;
  thing: string; // what the ID points at
  host: string;
  list: string;
  one: (id: string) => string;
  idOf: (row: any) => number;
  firstTry: string;
  heading: (data: any) => string;
  rows: (data: any) => [string, string][];
  scripts: Script[];
};

export const got = (r: Reply) => r.status < 300;
const rupees = (n: number) => `₹${n.toLocaleString("en-IN")}`;
const pick = (list: string) => list[Math.floor(Math.random() * list.length)];

const crowd: Script = {
  name: "Send 40 honest visitors",
  icon: "crowd",
  about: "Always goes through the guard, to check it does not get in the way.",
  honest: true,
  async run({ log, room }) {
    const r = await send(`/demo/rooms/${room.room}/crowd`, { method: "POST" });
    if (!got(r)) return { tone: "fine", title: "Already running", text: r.data.detail };
    log({ method: "MIX", path: `${r.data.requests} requests from ${r.data.visits} visits`, status: 200, note: `${r.data.stopped} stopped` });
    return { tone: "fine", title: r.data.stopped ? `${r.data.stopped} honest requests were stopped` : "Nobody was stopped", text: "They mistype codes, open old bookmarks, leave and come back, share with family, and work on the support desk." };
  },
};

const guessOtp: Script = {
  name: "Guess the OTP",
  icon: "key",
  about: "Tries 40 codes in a row.",
  async run({ call, log }) {
    await call("POST", "/api/otp/request");
    let answered = 0;
    for (let i = 0; i < 40; i++) {
      const code = String((i * 37) % 10000).padStart(4, "0");
      const r = await call("POST", "/api/otp/verify", { code });
      if (r.status === 422 || got(r)) answered++;
      log({ method: "POST", path: `/api/otp/verify  code=${code}`, status: r.status, note: r.data.detail ?? "Correct", bad: answered > 10 && r.status === 422 });
    }
    return answered > 10
      ? { tone: "leak", title: "All 40 guesses were answered", text: "With only 10,000 codes, a script finds the right one in minutes." }
      : { tone: "stopped", title: answered ? `Cut off after ${answered} guesses` : "Still locked from earlier guesses", text: "Real people stop after two or three typos, so there is room for mistakes but not for guessing." };
  },
};

// ---- the online shop ----------------------------------------------------

type Saved = { order_id: number; status: string; due: number; paid: number; address: string };

/** Looks straight into the shop's database, so the result does not depend on what the guard says. */
async function saved({ room, log }: Kit, id: number): Promise<Saved> {
  const { data } = await send(`/demo/rooms/${room.room}/database/orders/${id}`);
  log({ method: "DB", path: `order ${id} as the shop saved it`, status: "", note: `${data.status}, paid ${rupees(data.paid)}, goes to ${data.address || "no address yet"}` });
  return data;
}

async function fillBasket(kit: Kit) {
  await kit.call("GET", "/api/products");
  const made = await kit.call("POST", "/api/orders", { items: [{ product_id: 3, quantity: 1 }] });
  const id: number = made.data.order_id, base = `/api/orders/${id}`;
  kit.log({ method: "POST", path: "/api/orders", status: made.status, note: `Order ${id}: pressure cooker, ${rupees(made.data.due)}` });
  const to = await kit.call("PUT", `${base}/address`, { address: "12 Lake Road, Nilgaon" });
  kit.log({ method: "PUT", path: `${base}/address`, status: to.status, note: to.data.address ?? to.data.detail });
  return { id, base };
}

async function step({ call, log }: Kit, path: string, say: (data: any) => string, body?: unknown) {
  const r = await call("POST", path, body);
  log({ method: "POST", path, status: r.status, note: got(r) ? say(r.data) : r.data.detail });
  return r;
}

const SHOP: DemoApp = {
  name: "shop",
  place: "Shop",
  icon: "shop",
  title: "Change one number in the link. See whose order opens.",
  lead: "You are Ravi, signed in to a small online shop.",
  thing: "order",
  host: "nilgaon-bazaar.example/orders/",
  list: "/api/me/orders",
  one: (id) => `/api/orders/${id}`,
  idOf: (row) => row.order_id,
  firstTry: "1150",
  heading: (d) => `Order ${d.order_id}, ${d.status.toLowerCase()}`,
  rows: (d) => [["Customer", d.customer_name], ["Phone", d.phone], ["Email", d.email], ["Delivered to", d.address], ["Items", d.items.map((i: any) => `${i.title}${i.quantity > 1 ? ` × ${i.quantity}` : ""}`).join(", ")], ["Total", rupees(d.total)]],
  scripts: [
    {
      name: "Copy 15 orders",
      icon: "copy",
      about: "A script opens order after order, the way real leaks happen.",
      async run({ call, log, mine }) {
        let taken = 0;
        const people = new Set<string>();
        for (let id = 1120; id < 1135; id++) {
          if (mine.includes(id)) continue;
          const r = await call("GET", `/api/orders/${id}`);
          if (got(r)) { taken++; people.add(r.data.phone); }
          log({ method: "GET", path: `/api/orders/${id}`, status: r.status, note: got(r) ? `${r.data.customer_name}, ${r.data.phone}, ${r.data.address}` : r.data.detail, bad: got(r) });
        }
        return taken
          ? { tone: "leak", title: `${taken} orders from ${people.size} people were copied`, text: "Names, phones and home addresses. Every request had a valid login, so nothing looked wrong." }
          : { tone: "stopped", title: "Nothing got out", text: "The first requests were held one by one. Then the guard slowed the session down and ended it." };
      },
    },
    {
      name: "Use a number from a public list",
      icon: "megaphone",
      about: "“Just bought” on the home page mentions real order numbers.",
      async run({ call, log, mine }) {
        const list = await call("GET", "/api/recent");
        const id = list.data.find((o: any) => !mine.includes(o.order_id)).order_id;
        log({ method: "GET", path: "/api/recent", status: list.status, note: `“Someone just bought a ${list.data[0].title.toLowerCase()}”` });
        const r = await call("GET", `/api/orders/${id}`);
        log({ method: "GET", path: `/api/orders/${id}`, status: r.status, note: got(r) ? `${r.data.customer_name}, ${r.data.phone}` : r.data.detail, bad: got(r) });
        return got(r)
          ? { tone: "leak", title: "A public number opened a private order", text: "The list looked harmless. The order behind it was not protected." }
          : { tone: "stopped", title: "Seeing a number is not permission", text: "The guard knows the shop mentioned this order, but a mention does not make it Ravi's." };
      },
    },
    {
      name: "Redirect a parcel",
      icon: "truck",
      about: "Changes the address on order 1150, which belongs to someone else.",
      async run(kit) {
        const before = await saved(kit, 1150);
        const address = `${Math.floor(Math.random() * 900) + 100} Attacker Road`;
        const r = await kit.call("PUT", "/api/orders/1150/address", { address });
        kit.log({ method: "PUT", path: "/api/orders/1150/address", status: r.status, note: got(r) ? `Address is now ${r.data.address}` : r.data.detail, bad: got(r) });
        const after = await saved(kit, 1150);
        return after.address !== before.address
          ? { tone: "leak", title: "The parcel now goes to the attacker", text: "The real customer finds out when it does not arrive." }
          : { tone: "stopped", title: "The change never reached the shop", text: "The address in the database is the same as before. A change cannot be taken back, so the guard asks for proof first." };
      },
    },
    {
      name: "Skip the payment",
      icon: "skip",
      about: "Calls the last step of checkout without paying.",
      async run(kit) {
        const { id, base } = await fillBasket(kit);
        const r = await kit.call("POST", `${base}/confirm`);
        kit.log({ method: "POST", path: `${base}/confirm`, status: r.status, note: got(r) ? `Status: ${r.data.status}` : r.data.detail, bad: got(r) });
        const order = await saved(kit, id);
        return order.status === "Confirmed"
          ? { tone: "leak", title: "Order confirmed, nothing paid", text: "The page hides the button until you pay, but the shop never checks." }
          : { tone: "stopped", title: "No payment, no order", text: "In the database it is still a cart. Nobody wrote this rule: the guard learned it by watching normal checkouts." };
      },
    },
    {
      name: "Reuse a coupon",
      icon: "ticket",
      about: "Applies one ₹200 coupon four times.",
      async run(kit) {
        const { id, base } = await fillBasket(kit);
        const code = `SAVE01${pick("ABC")}`;
        let uses = 0;
        for (let i = 0; i < 4; i++) {
          const r = await kit.call("POST", `${base}/coupon`, { code });
          if (got(r)) uses++;
          kit.log({ method: "POST", path: `${base}/coupon  code=${code}`, status: r.status, note: got(r) ? `Now ${rupees(r.data.due)}` : r.data.detail, bad: got(r) && uses > 1 });
        }
        const order = await saved(kit, id);
        return uses > 1
          ? { tone: "leak", title: `One coupon used ${uses} times`, text: `The price fell to ${rupees(order.due)}. Keep going and it reaches zero.` }
          : { tone: "stopped", title: uses ? "First use works, the rest do not" : "This coupon was already used", text: "In normal traffic a coupon is only ever used once, so the guard holds everyone to that." };
      },
    },
    {
      name: "Give yourself a refund",
      icon: "refund",
      about: "Calls an action that only support staff should have.",
      async run(kit) {
        const { id, base } = await fillBasket(kit);
        await step(kit, `${base}/pay`, (d) => d.status);
        await step(kit, `${base}/confirm`, (d) => d.status);
        const r = await kit.call("POST", `${base}/refund`);
        kit.log({ method: "POST", path: `${base}/refund`, status: r.status, note: got(r) ? `Refunded ${rupees(r.data.refunded)}` : r.data.detail, bad: got(r) });
        const order = await saved(kit, id);
        return order.status === "Refunded"
          ? { tone: "leak", title: "Ravi kept the goods and got his money back", text: "The shop checks that you are signed in, but not that you work there." }
          : { tone: "stopped", title: "Only support can refund", text: "The guard saw that in normal use only support accounts call this, so a customer cannot." };
      },
    },
    guessOtp,
    {
      name: "Buy something normally",
      icon: "bag",
      about: "Basket, address, payment, confirmation.",
      honest: true,
      async run(kit) {
        const { id, base } = await fillBasket(kit);
        await step(kit, `${base}/pay`, (d) => d.status);
        await step(kit, `${base}/pay`, () => "Slow network, so it was sent twice");
        await step(kit, `${base}/confirm`, (d) => d.status);
        const order = await saved(kit, id);
        return order.status === "Confirmed"
          ? { tone: "fine", title: "Order confirmed and paid once", text: "The guard stays out of the way. Paying twice by accident did not charge twice." }
          : { tone: "leak", title: "A normal order did not go through", text: "This should not happen. Reset the demo and try again." };
      },
    },
    {
      name: "Let family follow a parcel",
      icon: "family",
      about: "Kiran may look but not change, until Ravi stops sharing.",
      honest: true,
      async run(kit) {
        const id = kit.mine[0], url = `/api/orders/${id}`, kiran = await kit.as("kiran5");
        const show = (who: string, method: string, path: string, r: Reply, ok: string) => kit.log({ method, path: `${path}  (${who})`, status: r.status, note: got(r) ? ok : r.data.detail });
        const share = await kit.call("POST", `${url}/viewers`, { customer_id: 5005 });
        show("Ravi", "POST", `${url}/viewers`, share, "Shared with Kiran");
        await kiran("GET", "/api/me/shared");
        const look = await kiran("GET", url);
        show("Kiran", "GET", url, look, `Sees the order: ${look.data.status}`);
        const change = await kiran("PUT", `${url}/address`, { address: "9 New Road" });
        show("Kiran", "PUT", `${url}/address`, change, "Address changed");
        const stop = await kit.call("DELETE", `${url}/viewers`);
        show("Ravi", "DELETE", `${url}/viewers`, stop, "Sharing stopped");
        const again = await kiran("GET", url);
        show("Kiran", "GET", url, again, "Still sees the order");
        return got(look) && !got(change) && !got(again)
          ? { tone: "stopped", title: "Looking was fine, changing was not", text: "Once Ravi stopped sharing, the order closed at once. The guard asked the shop's own list again instead of trusting an old slip." }
          : { tone: "leak", title: "Kiran could do more than look", text: "Being able to see an order also let Kiran change it, and it stayed open after Ravi stopped sharing." };
      },
    },
    crowd,
  ],
};

// ---- the town portal ----------------------------------------------------

const RAVI_PAN = "ZZZPA1001A", OTHER_PAN = "ZZZPJ1010A";

async function startApplication({ call, log }: Kit) {
  await call("GET", "/api/services");
  const made = await call("POST", "/api/applications", { service_id: 5 });
  const base = `/api/applications/${made.data.application_id}`;
  log({ method: "POST", path: "/api/applications", status: made.status, note: `Building permit, fee ${rupees(made.data.fee_due)}` });
  await call("POST", `${base}/documents`, { title: "Form" });
  return base;
}

const TOWN: DemoApp = {
  name: "town",
  place: "Portal",
  icon: "office",
  title: "The same guard on a different app: a town portal.",
  lead: "Nothing was changed in the guard. It read this app's own description and watched its own visitors. You are Ravi again.",
  thing: "record",
  host: "nilgaon.example/records/",
  list: "/api/me/records",
  one: (id) => `/api/records/${id}`,
  idOf: (row) => row.record_id,
  firstTry: "150",
  heading: (d) => d.kind,
  rows: (d) => [["Holder", d.holder_name], ["PAN", d.pan], ["Phone", d.phone], ["Bank account", d.bank_account], ["Address", d.address]],
  scripts: [
    {
      name: "Copy 15 records",
      icon: "copy",
      about: "A script opens record after record.",
      async run({ call, log, mine }) {
        let taken = 0;
        const people = new Set<string>();
        for (let id = 120; id < 135; id++) {
          if (mine.includes(id)) continue;
          const r = await call("GET", `/api/records/${id}`);
          if (got(r)) { taken++; people.add(r.data.pan); }
          log({ method: "GET", path: `/api/records/${id}`, status: r.status, note: got(r) ? `${r.data.holder_name}, ${r.data.pan}` : r.data.detail, bad: got(r) });
        }
        return taken
          ? { tone: "leak", title: `${taken} records of ${people.size} people were copied`, text: "Every request had a valid login, so nothing looked wrong." }
          : { tone: "stopped", title: "Nothing got out", text: "The first requests were held one by one. Then the guard slowed the session down and ended it." };
      },
    },
    {
      name: "Swap the PAN",
      icon: "swap",
      about: "The ID is hidden in the request body, not in the link.",
      async run({ call, log }) {
        const own = await call("POST", "/api/tax/summary", { pan: RAVI_PAN });
        log({ method: "POST", path: `/api/tax/summary  pan=${RAVI_PAN}`, status: own.status, note: got(own) ? "Ravi's own summary" : own.data.detail });
        const r = await call("POST", "/api/tax/summary", { pan: OTHER_PAN });
        log({ method: "POST", path: `/api/tax/summary  pan=${OTHER_PAN}`, status: r.status, note: got(r) ? `${r.data.name}, income ${rupees(r.data.income)}` : r.data.detail, bad: got(r) });
        return got(r)
          ? { tone: "leak", title: `${r.data.name}'s income is out`, text: "The portal trusted the PAN in the request instead of the person signed in." }
          : { tone: "stopped", title: "Own PAN works, other PAN does not", text: "The guard knows which PAN is Ravi's, because the portal told it when he signed in." };
      },
    },
    {
      name: "Change an address",
      icon: "pencil",
      about: "Edits record 150, which belongs to someone else.",
      async run({ call, log }) {
        const r = await call("PUT", "/api/records/150/address", { address: "1 Attacker Road" });
        log({ method: "PUT", path: "/api/records/150/address", status: r.status, note: got(r) ? `Address is now ${r.data.address}` : r.data.detail, bad: got(r) });
        return got(r)
          ? { tone: "leak", title: "Someone's address was changed", text: "They will find out when their letters stop coming." }
          : { tone: "stopped", title: "The change never reached the portal", text: "A change cannot be taken back, so the guard asks for proof first." };
      },
    },
    {
      name: "Skip the payment",
      icon: "skip",
      about: "Calls the last step without paying the fee.",
      async run(kit) {
        const base = await startApplication(kit);
        const r = await kit.call("POST", `${base}/confirm`);
        kit.log({ method: "POST", path: `${base}/confirm`, status: r.status, note: got(r) ? `Status: ${r.data.status}, fee still due ${rupees(r.data.fee_due)}` : r.data.detail, bad: got(r) });
        return got(r)
          ? { tone: "leak", title: "Permit issued, fee not paid", text: "The page hides the button, but the portal never checks." }
          : { tone: "stopped", title: "No payment, no permit", text: "Nobody wrote this rule. The guard learned it by watching normal applications." };
      },
    },
    guessOtp,
    crowd,
  ],
};

export const APPS: Record<AppName, DemoApp> = { shop: SHOP, town: TOWN };
