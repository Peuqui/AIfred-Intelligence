// AbortSignal.any came with Chrome 116; VueFinder's upload calls it, and on the Android 6 tablet (Chrome 106) every upload
// in the file requester failed. Added only where the browser has none.
if (!AbortSignal.any) {
  AbortSignal.any = (signals: AbortSignal[]): AbortSignal => {
    const controller = new AbortController();
    const follow = (signal: AbortSignal) => controller.abort(signal.reason);
    for (const signal of signals) {
      if (signal.aborted) {
        follow(signal);
        break;
      }
      signal.addEventListener("abort", () => follow(signal), { once: true, signal: controller.signal });
    }
    return controller.signal;
  };
}

export {};
