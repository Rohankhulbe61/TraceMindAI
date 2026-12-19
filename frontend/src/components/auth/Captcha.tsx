import { Turnstile } from '@marsidev/react-turnstile';
import { turnstileSiteKey } from './captchaUtils';

export function Captcha({ onChange }: { onChange: (token?: string) => void }) {
  const siteKey = turnstileSiteKey();
  if (!siteKey) return null;
  return (
    <Turnstile
      siteKey={siteKey}
      onSuccess={onChange}
      onExpire={() => onChange()}
      onError={() => onChange()}
    />
  );
}
