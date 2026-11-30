import { useEffect, useState, type ImgHTMLAttributes } from 'react';

type Props = Omit<ImgHTMLAttributes<HTMLImageElement>, 'src'> & { src: string; fallback: string };

/** An image that switches to a fallback picture once if the first one cannot be loaded. */
export function SafeImage({ src, fallback, alt, ...rest }: Props) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [src]);
  return <img {...rest} src={failed ? fallback : src} alt={alt} onError={() => setFailed(true)} />;
}
