// Notify this device too (web/includes/push_on.html, catalogue/push.py): the same alerts as a notification beside
// their emails. The box is shown only where the browser can do it. Turning it on asks the browser's leave, has it
// make a notification address for this device and posts that to the site with the page's token; turning it off
// has the browser drop the address and the site forget it. Nothing here is needed for the alerts' emails.
(() => {
  const box = document.querySelector("[data-push]");
  if (!box || !("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return;
  const status = box.querySelector("[data-push-status]");
  const onButton = box.querySelector("[data-push-on]");
  const stopButton = box.querySelector("[data-push-stop]");
  const csrf = box.querySelector("input[name=csrfmiddlewaretoken]").value;
  const say = (name) => { status.textContent = box.dataset[name] || ""; };
  const show = (on) => { onButton.hidden = on; stopButton.hidden = !on; };
  const send = (url, fields) => fetch(url, {
    method: "POST", credentials: "same-origin", body: new URLSearchParams(fields),
    headers: { "X-CSRFToken": csrf, "Content-Type": "application/x-www-form-urlencoded" },
  });
  // The site's public key as the browser takes it: the bytes its base64 spells.
  const keyBytes = (text) => {
    const padded = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4);
    return Uint8Array.from(atob(padded), (letter) => letter.charCodeAt(0));
  };
  const keep = async (subscription) => {
    const made = subscription.toJSON();
    const response = await send(box.dataset.pushUrl, {
      token: box.dataset.pushToken, endpoint: made.endpoint, p256dh: made.keys.p256dh, auth: made.keys.auth,
    });
    if (!response.ok) throw new Error("refused");
  };
  const subscribe = async (registration) => {
    const options = { userVisibleOnly: true, applicationServerKey: keyBytes(box.dataset.pushKey) };
    try {
      return await registration.pushManager.subscribe(options);
    } catch (error) {
      // An address made for an older key of the site's: dropped, and made again for today's.
      const old = await registration.pushManager.getSubscription();
      if (!old) throw error;
      await old.unsubscribe();
      return registration.pushManager.subscribe(options);
    }
  };
  box.hidden = false;

  // A device that is on already is kept for this address again without a word: its last alert may have ended,
  // which forgets the device, and this page is where the next one is confirmed.
  (async () => {
    if (Notification.permission !== "granted") return;
    const registration = await navigator.serviceWorker.getRegistration();
    const subscription = registration && await registration.pushManager.getSubscription();
    if (!subscription) return;
    try {
      await keep(subscription);
      show(true);
      say("saidOn");
    } catch (error) { /* the button is still there to press */ }
  })();

  onButton.addEventListener("click", async () => {
    onButton.disabled = true;
    try {
      if ((await Notification.requestPermission()) !== "granted") {
        say("saidBlocked");
        return;
      }
      await navigator.serviceWorker.register(box.dataset.worker);
      await keep(await subscribe(await navigator.serviceWorker.ready));
      show(true);
      say("saidOn");
    } catch (error) {
      say("saidFailed");
    } finally {
      onButton.disabled = false;
    }
  });

  stopButton.addEventListener("click", async () => {
    stopButton.disabled = true;
    try {
      const registration = await navigator.serviceWorker.getRegistration();
      const subscription = registration && await registration.pushManager.getSubscription();
      if (subscription) {
        await send(box.dataset.pushOffUrl, { endpoint: subscription.endpoint });
        await subscription.unsubscribe();
      }
      show(false);
      say("saidOff");
    } catch (error) {
      say("saidFailed");
    } finally {
      stopButton.disabled = false;
    }
  });
})();
