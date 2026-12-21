import { apiRequest } from "@/lib/api/client";
import type {
  AuthSessionResponse,
  ForgotPasswordResponse,
  MeResponse,
  MessageResponse,
  MfaConfirmResponse,
  MfaEnrollResponse,
  RegisterResponse,
  SessionSummary,
} from "@/types/auth";

export async function registerUser(payload: {
  full_name: string;
  email: string;
  password: string;
}): Promise<RegisterResponse> {
  const res = await apiRequest<RegisterResponse>("/auth/register", {
    method: "POST",
    body: payload,
  });
  return res.data;
}

export async function verifyEmailToken(token: string): Promise<MessageResponse> {
  const res = await apiRequest<MessageResponse>("/auth/verify-email", {
    method: "POST",
    body: { token },
  });
  return res.data;
}

export async function loginWithPassword(payload: {
  email: string;
  password: string;
}): Promise<AuthSessionResponse> {
  const res = await apiRequest<AuthSessionResponse>("/auth/login", {
    method: "POST",
    body: payload,
  });
  return res.data;
}

export async function verifyMfaChallenge(payload: {
  challenge_token: string;
  code: string;
}): Promise<AuthSessionResponse> {
  const res = await apiRequest<AuthSessionResponse>("/auth/mfa/verify-login", {
    method: "POST",
    body: payload,
  });
  return res.data;
}

export async function logoutSession(): Promise<MessageResponse> {
  const res = await apiRequest<MessageResponse>("/auth/logout", { method: "POST" });
  return res.data;
}

export async function logoutAllSessions(): Promise<MessageResponse> {
  const res = await apiRequest<MessageResponse>("/auth/logout-all", { method: "POST" });
  return res.data;
}

export async function fetchMe(signal?: AbortSignal): Promise<MeResponse> {
  const res = await apiRequest<MeResponse>("/auth/me", { method: "GET", signal });
  return res.data;
}

export async function fetchSessions(signal?: AbortSignal): Promise<SessionSummary[]> {
  const res = await apiRequest<SessionSummary[]>("/auth/sessions", { method: "GET", signal });
  return res.data;
}

export async function revokeSessionById(sessionId: string): Promise<MessageResponse> {
  const res = await apiRequest<MessageResponse>(`/auth/sessions/${sessionId}`, {
    method: "DELETE",
  });
  return res.data;
}

export async function requestPasswordReset(email: string): Promise<ForgotPasswordResponse> {
  const res = await apiRequest<ForgotPasswordResponse>("/auth/password/forgot", {
    method: "POST",
    body: { email },
  });
  return res.data;
}

export async function completePasswordReset(payload: {
  token: string;
  new_password: string;
}): Promise<MessageResponse> {
  const res = await apiRequest<MessageResponse>("/auth/password/reset", {
    method: "POST",
    body: payload,
  });
  return res.data;
}

export async function startMfaEnrollment(): Promise<MfaEnrollResponse> {
  const res = await apiRequest<MfaEnrollResponse>("/auth/mfa/enroll", { method: "POST" });
  return res.data;
}

export async function confirmMfaEnrollment(code: string): Promise<MfaConfirmResponse> {
  const res = await apiRequest<MfaConfirmResponse>("/auth/mfa/confirm", {
    method: "POST",
    body: { code },
  });
  return res.data;
}

export async function disableMfa(payload: {
  current_password: string;
  code: string;
}): Promise<MessageResponse> {
  const res = await apiRequest<MessageResponse>("/auth/mfa/disable", {
    method: "POST",
    body: payload,
  });
  return res.data;
}
