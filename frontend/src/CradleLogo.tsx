import { Tooltip } from 'antd'

export const FULL_NAME = 'Comprehensive Reasoning Agent for Data-driven Life-cycle Evaluation'
const FONT = "Outfit, Inter, 'Helvetica Neue', Arial, sans-serif"

/** CRADLE wordmark: a brush-stroke c (light jade at the thin top, deep pine at the heavy base)
 *  with a small leaf resting inside, followed by "radle". The full name shows on hover. */
export default function CradleLogo({ height = 36 }: { height?: number }) {
  return (
    <Tooltip title={FULL_NAME} placement="right">
      <svg
        role="img"
        aria-label="CRADLE"
        height={height}
        viewBox="22 58 360 100"
        style={{ display: 'block', cursor: 'default' }}
      >
      <defs>
      <linearGradient id="cradle-tg0" gradientUnits="userSpaceOnUse" x1="84.4" y1="76.0" x2="74.2" y2="144.0">
      <stop offset="0" stopColor="#5BBF93"/>
      <stop offset="1" stopColor="#143D33"/>
      </linearGradient>
      </defs>
      <path d="M88.76 82.50 L86.65 80.59 L84.40 78.83 L82.01 77.25 L79.49 75.85 L76.87 74.64 L74.15 73.64 L71.36 72.85 L68.50 72.27 L65.60 71.91 L62.67 71.77 L59.72 71.86 L56.79 72.18 L53.87 72.73 L51.00 73.50 L48.19 74.49 L45.45 75.69 L42.81 77.11 L40.27 78.74 L37.86 80.56 L35.59 82.56 L33.47 84.74 L31.52 87.09 L29.75 89.58 L28.17 92.21 L26.80 94.97 L25.63 97.83 L24.69 100.78 L23.98 103.80 L23.49 106.88 L23.25 110.00 L23.25 113.14 L23.48 116.27 L23.96 119.39 L24.68 122.47 L25.64 125.50 L26.83 128.45 L28.25 131.31 L29.88 134.07 L31.73 136.69 L33.79 139.18 L36.03 141.50 L38.46 143.65 L41.05 145.62 L43.79 147.39 L46.66 148.94 L49.66 150.27 L52.76 151.38 L55.94 152.24 L59.19 152.86 L62.49 153.22 L65.82 153.34 L69.15 153.19 L72.47 152.79 L75.77 152.14 L79.01 151.23 L82.18 150.07 L85.26 148.67 L88.23 147.03 L91.08 145.16 L93.78 143.07 L79.72 127.46 L78.41 128.72 L77.00 129.87 L75.50 130.92 L73.91 131.86 L72.25 132.67 L70.52 133.36 L68.73 133.91 L66.90 134.33 L65.03 134.60 L63.14 134.73 L61.23 134.72 L59.32 134.56 L57.41 134.25 L55.53 133.79 L53.68 133.18 L51.87 132.43 L50.12 131.54 L48.43 130.51 L46.82 129.35 L45.30 128.06 L43.87 126.65 L42.55 125.13 L41.34 123.51 L40.26 121.78 L39.31 119.97 L38.50 118.09 L37.84 116.14 L37.32 114.13 L36.95 112.08 L36.75 110.00 L36.71 107.90 L36.82 105.79 L37.10 103.69 L37.55 101.61 L38.15 99.56 L38.92 97.55 L39.84 95.60 L40.92 93.72 L42.14 91.91 L43.50 90.20 L45.00 88.59 L46.62 87.10 L48.36 85.73 L50.21 84.49 L52.15 83.39 L54.19 82.44 L56.30 81.65 L58.47 81.02 L60.70 80.56 L62.96 80.27 L65.25 80.15 L67.55 80.21 L69.85 80.45 L72.13 80.86 L74.39 81.46 L76.60 82.22 L78.75 83.16 L80.84 84.27 L82.84 85.54 L84.74 86.96Z" fill="url(#cradle-tg0)"/>
      <circle cx="86.75" cy="84.73" r="3.00" fill="#5BBF93"/>
      <circle cx="86.75" cy="135.27" r="10.50" fill="#143D33"/>
      <path transform="rotate(-28 66 125)" d="M58.5 125 Q66 118.5 73.5 125 Q66 131.5 58.5 125Z" fill="#2FA37A"/>
      <text x="128" y="146" textAnchor="middle" fontFamily={FONT} fontSize="108" fontWeight="600" fill="#143D33">r</text>
      <text x="183" y="146" textAnchor="middle" fontFamily={FONT} fontSize="108" fontWeight="600" fill="#143D33">a</text>
      <text x="251" y="146" textAnchor="middle" fontFamily={FONT} fontSize="108" fontWeight="600" fill="#143D33">d</text>
      <text x="301" y="146" textAnchor="middle" fontFamily={FONT} fontSize="108" fontWeight="600" fill="#143D33">l</text>
      <text x="352" y="146" textAnchor="middle" fontFamily={FONT} fontSize="108" fontWeight="600" fill="#143D33">e</text>
      </svg>
    </Tooltip>
  )
}
