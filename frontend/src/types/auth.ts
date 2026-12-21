/** Shared frontend types mirroring Step 3 backend identity & auth schemas. */

export type UserStatus = "pending_verification" | "active" | "suspended" | "disabled";
export type MembershipStatus = "invited" | "active" | "suspended" | "revoked";

export interface UserProfile {
  id: string;
  full_name: string;
  email: string;
  status: UserStatus;
  email_verified_at: string | null;
  is_platform_admin: boolean;
  mfa_enabled: boolean;
  last_login_at: string | null;
  created_at: string;
}

export interface MembershipSummary {
  id: string;
  organization_id: string;
  organization_name: string;
  organization_slug: string;
  status: MembershipStatus;
  all_branches: boolean;
  roles: string[];
  permissions: string[];
  branch_ids: string[];
}

export interface AuthSessionResponse {
  mfa_required: boolean;
  challenge_token: string | null;
  access_token_expires_at: string | null;
  user: UserProfile | null;
  csrf_token: string | null;
}

export interface MeResponse {
  user: UserProfile;
  session_id: string;
  mfa_verified: boolean;
  memberships: MembershipSummary[];
}

export interface SessionSummary {
  id: string;
  mfa_verified: boolean;
  user_agent: string | null;
  ip_address: string | null;
  expires_at: string;
  last_used_at: string | null;
  created_at: string;
  is_current: boolean;
}

export interface RegisterResponse {
  message: string;
  email_delivery_configured: boolean;
}

export interface ForgotPasswordResponse {
  message: string;
  email_delivery_configured: boolean;
}

export interface MessageResponse {
  message: string;
}

export interface MfaEnrollResponse {
  provisioning_uri: string;
  issuer: string;
  account_name: string;
  secret: string;
}

export interface MfaConfirmResponse {
  enabled: boolean;
  recovery_codes: string[];
}
