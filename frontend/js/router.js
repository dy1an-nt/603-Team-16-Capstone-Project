// Hash routes, so every page lives in index.html and the uploaded resume and
// its results stay in memory while the user moves between pages.
const ROUTES = {
  home: { label: "Home", guestOnly: true },
  account: { label: "Account" },
  upload: { label: "Upload", membersOnly: true },
  analyze: { label: "Job match", membersOnly: true },
  results: { label: "Results", membersOnly: true },
  history: { label: "History", membersOnly: true },
};

let shownRoute = null;

function routeHash(route) {
  return route === "home" ? "#/" : `#/${route}`;
}

function requestedRoute() {
  const name = location.hash.replace(/^#\/?/, "");
  return Object.hasOwn(ROUTES, name) ? name : "home";
}

function showRoute() {
  const loggedIn = api.isLoggedIn();
  let route = requestedRoute();
  if (ROUTES[route].membersOnly && !loggedIn) route = "account";
  if (ROUTES[route].guestOnly && loggedIn) route = "upload";

  // replaceState, not location.hash, so a redirect adds no history entry and fires no hashchange.
  const hash = routeHash(route);
  if (location.hash !== hash && !(route === "home" && location.hash === "")) {
    history.replaceState(null, "", hash);
  }

  for (const page of document.querySelectorAll("[data-page]")) {
    page.hidden = page.dataset.page !== route;
  }
  for (const link of document.querySelectorAll(".site-nav a")) {
    if (link.getAttribute("href") === hash) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.title = `${ROUTES[route].label} - Resume Reviewer`;

  // Move focus to the new page's heading so screen readers announce the change.
  if (shownRoute !== null && shownRoute !== route) {
    window.scrollTo(0, 0);
    document.querySelector(`[data-page="${route}"] :is(h1, h2)`)?.focus({ preventScroll: true });
  }
  shownRoute = route;
}

function goTo(route) {
  history.pushState(null, "", routeHash(route));
  showRoute();
}

window.addEventListener("hashchange", showRoute);
