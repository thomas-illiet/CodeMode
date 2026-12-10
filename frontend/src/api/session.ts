import { inject, provide, shallowRef } from "vue";
import type { InjectionKey } from "vue";
import { sessionApi, sessionExpired, setCsrfToken } from "./client";
import type { User } from "./client";
import { useResource } from "./useResource";

const sessionKey: InjectionKey<ReturnType<typeof createSession>> = Symbol("portal session");

/** Creates the reactive session state shared by the application. */
function createSession() {
  const user = shallowRef<User | null>(null);
  const loginUrl = shallowRef("/auth/login");
  const serviceAccountLoginEnabled = shallowRef(false);

  /** Applies a session response to user, login, and CSRF state. */
  function apply(response: Awaited<ReturnType<typeof sessionApi.get>>) {
    user.value = response.user;
    if (response.login_url === "/auth/login") loginUrl.value = response.login_url;
    serviceAccountLoginEnabled.value = response.service_account_login_enabled ?? false;
    setCsrfToken(response.csrf_token);
  }

  const { loading, error, refresh } = useResource(async (signal) => {
    const response = await sessionApi.get(signal);
    if (signal.aborted) return;
    apply(response);
  });

  /** Clears the authenticated user and cached CSRF token. */
  function clear() {
    user.value = null;
    setCsrfToken(null);
  }

  /** Ends the server session and clears local authentication state. */
  async function logout() {
    await sessionApi.logout();
    clear();
  }

  /** Authenticates a service account and applies the returned session. */
  async function login(login: string, password: string) {
    apply(await sessionApi.login(login, password));
  }

  return { user, loginUrl, serviceAccountLoginEnabled, loading, error, refresh, clear, login, logout };
}

/** Creates and provides the application session to descendant components. */
export function provideSession() {
  const session = createSession();
  provide(sessionKey, session);
  return { ...session, sessionExpired };
}

/** Returns the session provided by the application root. */
export function useSession() {
  const session = inject(sessionKey);
  if (!session) throw new Error("Missing portal session");
  return session;
}
