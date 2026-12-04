// Remote access: set once by AuthGate (App.js) from /api/auth/status before the dashboard renders.
export const authState = { required: false, role: null, user: null };

// The session ended (signed out, password changed, cookie expired): reload, and AuthGate shows the sign-in page.
export function onUnauthorized() {
  window.location.reload();
}
