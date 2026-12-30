import { getActiveLocale, type Locale } from './i18n.ts';

export interface HumanizedError {
  message: string;
  hint: string;
  helpTopicId: string;
  status?: number;
}

const RAW_FAILURE_PATTERNS = [
  /^Request failed \(\d+\)\.?$/i,
  /^Failed to fetch\.?$/i,
  /^NetworkError/i,
  /^TypeError:\s*Failed to fetch/i,
  /^Cannot reach the VIMAS API\./i,
];

function stripTraceback(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return '';
  if (/traceback \(most recent call last\)/i.test(trimmed)) {
    return '';
  }
  const firstLine = trimmed.split(/\r?\n/)[0]?.trim() ?? '';
  if (/^\s*at\s+\S+\s+\(/.test(firstLine)) {
    return '';
  }
  return firstLine;
}

function inferHelpTopicFromText(text: string, fallback: string): string {
  const lower = text.toLowerCase();
  if (/(rtsp|onvif|stream|mjpeg|camera.*offline|recorder|nvr|dvr)/i.test(lower)) {
    return 'troubleshoot-camera-stream';
  }
  if (/(model|onnx|yolo|weight|inference.*not|not loaded|not running)/i.test(lower)) {
    return 'troubleshoot-model-unavailable';
  }
  if (/(upload|video|ffmpeg|codec|mp4|analysis job|queue)/i.test(lower)) {
    return 'troubleshoot-video-analysis';
  }
  if (/(session|token|unauthori|forbidden|permission|sign in|login|credential)/i.test(lower)) {
    return 'troubleshoot-auth-permission';
  }
  if (/(conflict|version|stale|already exists|not found|archived)/i.test(lower)) {
    return 'troubleshoot-conflict-409';
  }
  return fallback;
}

function isRawSystemText(text: string): boolean {
  if (!text) return true;
  return RAW_FAILURE_PATTERNS.some((pattern) => pattern.test(text));
}

export function extractErrorStatus(error: unknown): number | undefined {
  if (error && typeof error === 'object' && 'status' in error) {
    const candidate = (error as { status?: unknown }).status;
    if (typeof candidate === 'number' && Number.isFinite(candidate)) {
      return candidate;
    }
  }
  const rawMessage = error instanceof Error ? error.message : typeof error === 'string' ? error : '';
  const match = rawMessage.match(/\b(?:status|code|failed)\s*\(?(\d{3})\)?/i);
  if (match) {
    return Number(match[1]);
  }
  if (/(failed to fetch|cannot reach the vimas api|networkerror|econnrefused)/i.test(rawMessage)) {
    return 0;
  }
  return undefined;
}

export function humanizeError(
  error: unknown,
  context?: string,
  localeOverride?: Locale,
): HumanizedError {
  const locale = localeOverride ?? getActiveLocale();
  const isSw = locale === 'sw';
  const status = extractErrorStatus(error);
  const rawInput =
    error instanceof Error
      ? error.message
      : typeof error === 'string'
        ? error
        : '';
  const cleanDetail = stripTraceback(rawInput);
  const contextPrefix = context
    ? isSw
      ? `Imeshindwa ${context.replace(/^could not\s+/i, '').replace(/\.$/, '')}. `
      : `Could not ${context.replace(/^could not\s+/i, '').replace(/\.$/, '')}. `
    : '';

  if (status === 0 || /(failed to fetch|cannot reach the vimas api|networkerror|econnrefused)/i.test(rawInput)) {
    return {
      status: 0,
      message: isSw
        ? `${contextPrefix}VIMAS haikuweza kuunganisha na huduma ya seva ya ndani.`
        : `${contextPrefix}VIMAS could not connect to the local backend service.`,
      hint: isSw
        ? 'Hakikisha seva ya FastAPI inafanya kazi kwenye mlango 8000, kisha jaribu tena.'
        : 'Confirm the backend server is running on port 8000, then retry.',
      helpTopicId: 'troubleshoot-api-offline',
    };
  }

  if (status === 401) {
    return {
      status: 401,
      message: !isRawSystemText(cleanDetail) && cleanDetail.length < 160 && !isSw
        ? cleanDetail
        : isSw
          ? 'Kipindi chako kimeisha muda au kinahitaji kuingia upya.'
          : 'Your session has expired or requires a fresh sign-in.',
      hint: isSw
        ? 'Ingia tena ili uendelee kufanya kazi kwa usalama.'
        : 'Sign in again to continue working safely.',
      helpTopicId: 'troubleshoot-auth-permission',
    };
  }

  if (status === 403) {
    return {
      status: 403,
      message: isSw
        ? 'Jukumu la akaunti yako halina ruhusa ya kufanya kitendo hiki.'
        : 'Your current account role does not have permission for this action.',
      hint: isSw
        ? 'Tumia akaunti yenye ruhusa au wasiliana na msimamizi wa mfumo.'
        : 'Switch to an authorized operator/admin account or contact your administrator.',
      helpTopicId: 'troubleshoot-auth-permission',
    };
  }

  if (status === 404) {
    const detail = !isRawSystemText(cleanDetail)
      ? cleanDetail
      : isSw
        ? 'Rekodi iliyoombwa haikupatikana.'
        : 'The requested record could not be found.';
    return {
      status: 404,
      message: `${contextPrefix}${detail}`,
      hint: isSw
        ? 'Huenda imehifadhiwa au imeondolewa. Onyesha upya ukurasa kuona orodha ya sasa.'
        : 'It may have been archived or removed. Refresh the view to see current items.',
      helpTopicId: inferHelpTopicFromText(cleanDetail, 'troubleshoot-conflict-409'),
    };
  }

  if (status === 409) {
    const detail = !isRawSystemText(cleanDetail)
      ? cleanDetail
      : isSw
        ? 'Sasisho jingine lilifanyika kabla ya mabadiliko yako kuhifadhiwa.'
        : 'Another update occurred before your change was saved.';
    return {
      status: 409,
      message: `${contextPrefix}${detail}`,
      hint: isSw
        ? 'Onyesha upya ukurasa kuona taarifa za hivi karibuni, kisha hifadhi tena.'
        : 'Refresh to load the latest record, then reapply your update if needed.',
      helpTopicId: 'troubleshoot-conflict-409',
    };
  }

  if (status === 400 || status === 422) {
    const detail = !isRawSystemText(cleanDetail)
      ? cleanDetail
      : isSw
        ? 'Baadhi ya taarifa zilizojazwa zinakosekana au hazifuati muundo sahihi.'
        : 'One or more entered values are missing or outside the allowed format.';
    return {
      status,
      message: `${contextPrefix}${detail}`,
      hint: isSw
        ? 'Kagua sehemu za fomu na sahihisha taarifa zilizoangaziwa kabla ya kujaribu tena.'
        : 'Review the form inputs and correct any highlighted fields before retrying.',
      helpTopicId: inferHelpTopicFromText(`${context ?? ''} ${cleanDetail}`, 'troubleshoot-video-analysis'),
    };
  }

  if (status !== undefined && status >= 500) {
    return {
      status,
      message: isSw
        ? `${contextPrefix}VIMAS imepata hitilafu ya ghafla ya seva wakati wa kukamilisha ombi hilo.`
        : `${contextPrefix}VIMAS encountered an unexpected server issue while completing that request.`,
      hint: isSw
        ? 'Subiri kidogo kisha jaribu tena, au fungua Utatuzi kwa mwongozo wa hatua.'
        : 'Wait a moment and try again, or open Troubleshooting for recovery steps.',
      helpTopicId: inferHelpTopicFromText(`${context ?? ''} ${cleanDetail}`, 'troubleshoot-api-offline'),
    };
  }

  const politeDetail = !isRawSystemText(cleanDetail)
    ? cleanDetail
    : isSw
      ? 'Kuna hitilafu iliyotokea wakati wa kukamilisha ombi hilo.'
      : 'Something went wrong while completing that request.';
  return {
    status,
    message: context && !politeDetail.toLowerCase().includes(context.toLowerCase())
      ? `${contextPrefix}${politeDetail}`
      : politeDetail,
    hint: isSw
      ? 'Kagua mipangilio yako au jaribu tena. Fungua Utatuzi ikiwa tatizo litaendelea.'
      : 'Check your settings or retry the action. Open Troubleshooting if this persists.',
    helpTopicId: inferHelpTopicFromText(`${context ?? ''} ${cleanDetail}`, 'troubleshoot-api-offline'),
  };
}
