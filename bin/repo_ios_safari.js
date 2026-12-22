// Executed only in the loopback copy served to the disposable iOS simulator.
(async () => {
  const report = (result) => fetch("/__bollard__/REPORT_TOKEN", {
    method: "POST", body: JSON.stringify(result)
  })
  const assert = (condition, label) => {
    if (!condition) throw new Error(label)
  }
  const wait = async (predicate, label) => {
    for (let i = 0; i < 150; i++) {
      if (predicate()) return
      await new Promise(resolve => setTimeout(resolve, 100))
    }
    throw new Error(label)
  }
  const find = selector => document.querySelector(selector)
  const visible = element => {
    if (!element) return false
    const r = element.getBoundingClientRect()
    return r.width > 0 && r.height > 0 && r.left >= -1 && r.right <= innerWidth + 1 &&
      r.top >= -1 && r.bottom <= innerHeight + 1 && getComputedStyle(element).visibility === "visible"
  }
  try {
    assert(/iPhone/.test(navigator.userAgent) && /Version\/.*Safari\//.test(navigator.userAgent), "Expected iPhone Safari")
    assert(window.__TENANT_ID__ === "EXPECTED_TENANT", "Unexpected tenant")
    const notice = () => find('[data-testid="pwa-install-notice"]')
    await wait(() => find("html.loaded") && find('[data-testid="onboarding-content"]') && notice(),
      "Missing hydrated onboarding or installation banner")
    const manifest = await fetch(find('link[rel="manifest"]').href).then(response => response.json())
    assert(manifest.display === "standalone" && manifest.start_url === "/", "Invalid standalone manifest")
    const launcher = notice().querySelector('button[aria-haspopup="dialog"]')
    const heading = find(".app-page h1")
    const box = notice().getBoundingClientRect()
    assert(visible(launcher) && visible(notice()) && Math.abs(box.top) <= 1 &&
      Math.abs(box.width - innerWidth) <= 1 && document.documentElement.scrollWidth <= innerWidth + 1,
      "Clipped or misplaced install controls")
    assert(heading && heading.getBoundingClientRect().top >= box.bottom - 1, "Install banner overlaps onboarding")
    const gauge = document.createElement("div")
    gauge.style.cssText = "position:fixed;visibility:hidden;padding-top:env(safe-area-inset-top, 0px)"
    document.body.append(gauge)
    const inset = parseFloat(getComputedStyle(gauge).paddingTop)
    gauge.remove()
    assert(launcher.getBoundingClientRect().top >= inset - 1 &&
      parseFloat(getComputedStyle(notice()).paddingTop) >= inset - 1, "Banner misses safe area")
    // Safari can report zero inset with browser chrome visible. Exercise the
    // app's existing CSS declaration with a synthetic notch in that case too.
    const rules = [...document.styleSheets].flatMap(sheet => [...sheet.cssRules])
    const rule = rules.find(r => r.selectorText && notice().matches(r.selectorText) &&
      r.style.paddingBlockStart.includes("env(safe-area-inset-top"))
    assert(rule, "Banner lacks its safe-area declaration")
    const original = rule.style.paddingBlockStart
    try {
      rule.style.paddingBlockStart = original.replace(/env\(safe-area-inset-top[^)]*\)/g, "47px")
      assert(parseFloat(getComputedStyle(notice()).paddingTop) >= 47 &&
        launcher.getBoundingClientRect().top >= 46 && visible(launcher) &&
        heading.getBoundingClientRect().top >= notice().getBoundingClientRect().bottom - 1,
        "Synthetic notch obscures install controls")
    } finally {
      rule.style.paddingBlockStart = original
    }
    launcher.focus()
    launcher.click()
    const dialog = () => find('dialog.install-dialog[open]')
    await wait(() => dialog()?.matches(":modal") && dialog().contains(document.activeElement), "Install dialog or focus missing")
    const pointer = dialog().querySelector('[data-testid="pwa-share-pointer"]')
    const flip = dialog().querySelector("button.guide-link")
    assert(pointer && flip && /add to home screen/i.test(dialog().textContent), "Missing Safari instructions")
    const edge = pointer.dataset.edge
    flip.click()
    await wait(() => ["top", "bottom"].includes(pointer.dataset.edge) && pointer.dataset.edge !== edge, "Arrow failed to flip")
    dialog().querySelector("button.done").click()
    await wait(() => !dialog() && document.activeElement === launcher, "Done failed to restore focus")
    await report({ok: true, width: innerWidth, height: innerHeight, inset})
  } catch (error) {
    await report({ok: false, message: String(error).slice(0, 145)})
  }
})()
