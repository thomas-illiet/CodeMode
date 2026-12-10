import { computed, onBeforeUnmount, reactive, shallowRef, watch } from "vue";
import type { CatalogDraft, CatalogProfile, WebAuthPolicy } from "../api/client";
import { authenticationLabel, blankCredentials } from "../credentials/credentialInput";
import type { AuthenticationMethod } from "../credentials/credentialInput";

type AuthenticationSelection = AuthenticationMethod | "deployment" | "none";

interface ConnectionFormOptions {
  draft?: CatalogDraft;
  privateMode?: boolean;
  endpoint: () => string;
  connectorId: () => string;
  profiles: () => CatalogProfile[];
}

/** Builds the stable identity used to compare authentication policies. */
function policyIdentity(policy?: WebAuthPolicy | null) {
  if (!policy) return "";
  return JSON.stringify([
    policy.method,
    policy.scope,
    policy.token_url ?? "",
    policy.discovery_url ?? "",
    policy.oauth_scope ?? "",
  ]);
}

/** Creates the reactive form state and reset rules for a catalog connection. */
export function useCatalogConnectionForm({ draft, privateMode, endpoint, connectorId, profiles }: ConnectionFormOptions) {
  const savedPolicy = draft?.authentication;
  const defaultMethod = privateMode || (draft && !draft.profile_id) ? "none" : "deployment";
  const auth = reactive({
    method: (savedPolicy?.method ?? defaultMethod) as AuthenticationSelection,
    scope: (savedPolicy?.scope ?? (privateMode ? "personal" : "shared")) as WebAuthPolicy["scope"],
    endpointKind: (savedPolicy?.discovery_url ? "discovery" : "token") as "token" | "discovery",
    oauthEndpoint: savedPolicy?.discovery_url ?? savedPolicy?.token_url ?? "",
    oauthScope: savedPolicy?.oauth_scope ?? "",
    profileId: draft?.profile_id ?? "",
  });
  const credentials = shallowRef(blankCredentials());
  const credentialVersion = shallowRef(0);
  const replaceCredentials = shallowRef(false);
  const confirmReset = shallowRef(false);
  const serverRequiresReset = shallowRef(false);

  const matchingProfiles = computed(() => profiles().filter((profile) => profile.endpoint === endpoint().trim()));
  const matchingProfile = computed(() => matchingProfiles.value.length === 1
    ? matchingProfiles.value[0]
    : matchingProfiles.value.find((profile) => profile.id === auth.profileId));
  const effectiveMethod = computed(() => auth.method === "deployment" || auth.method === "none" ? null : auth.method);
  const authentication = computed<WebAuthPolicy | undefined>(() => {
    const method = effectiveMethod.value;
    if (!method) return undefined;
    const policy: WebAuthPolicy = { method, scope: privateMode ? "personal" : auth.scope };
    if (method === "oauth") {
      const key = auth.endpointKind === "token" ? "token_url" : "discovery_url";
      policy[key] = auth.oauthEndpoint.trim();
      if (auth.oauthScope.trim()) policy.oauth_scope = auth.oauthScope.trim();
    }
    return policy;
  });
  const connection = computed(() => {
    const useDeploymentProfile = auth.method === "deployment";
    const profileId = useDeploymentProfile ? matchingProfile.value?.id : undefined;
    return {
      endpoint: endpoint().trim(),
      use_deployment_profile: useDeploymentProfile,
      ...(profileId ? { profile_id: profileId } : {}),
      ...(authentication.value ? { authentication: authentication.value } : {}),
    };
  });
  const connectionChanged = computed(() => Boolean(draft && (
    connection.value.endpoint !== (draft.endpoint ?? "")
    || (connection.value.profile_id ?? "") !== draft.profile_id
    || policyIdentity(authentication.value) !== policyIdentity(savedPolicy)
  )));
  const connectorIdChanged = computed(() => Boolean(draft && !privateMode && connectorId() !== draft.id));
  const requiresReset = computed(() => connectionChanged.value || connectorIdChanged.value || serverRequiresReset.value);
  const sharedAuthentication = computed(() => !privateMode && authentication.value?.scope === "shared");
  const showSharedCredentials = computed(() => sharedAuthentication.value && (
    !draft || requiresReset.value || replaceCredentials.value
  ));
  const authSummary = computed(() => {
    if (effectiveMethod.value) return authenticationLabel(effectiveMethod.value);
    if (auth.method === "none") return "No authentication";
    return matchingProfile.value?.label ?? "Deployment defaults";
  });
  const scopeSummary = computed(() => auth.scope === "shared" ? "Shared by the organization" : "Configured by each user");

  /** Resets credential inputs and remounts their fields to clear file controls. */
  function clearCredentials() {
    credentials.value = blankCredentials();
    credentialVersion.value += 1;
  }

  /** Requires explicit access-reset confirmation after a server conflict. */
  function requestResetConfirmation() {
    serverRequiresReset.value = true;
    confirmReset.value = false;
    clearCredentials();
  }

  watch(matchingProfiles, (available) => {
    if (available.some((profile) => profile.id === auth.profileId)) return;
    auth.profileId = available.find((profile) => profile.id === draft?.profile_id)?.id ?? "";
  });
  watch([
    () => connection.value.endpoint,
    () => connection.value.use_deployment_profile,
    () => connection.value.profile_id,
    () => policyIdentity(authentication.value),
    connectorId,
  ], () => {
    serverRequiresReset.value = false;
    confirmReset.value = false;
    clearCredentials();
  });
  watch(replaceCredentials, clearCredentials);
  onBeforeUnmount(() => { credentials.value = blankCredentials(); });

  return {
    auth,
    authentication,
    authSummary,
    confirmReset,
    connection,
    connectionChanged,
    connectorIdChanged,
    credentials,
    credentialVersion,
    effectiveMethod,
    matchingProfile,
    matchingProfiles,
    replaceCredentials,
    requestResetConfirmation,
    requiresReset,
    scopeSummary,
    sharedAuthentication,
    showSharedCredentials,
  };
}
