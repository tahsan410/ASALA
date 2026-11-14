import type { Config } from 'tailwindcss';

// Approved ASALA palette. Do not change without owner approval (see docs/DECISIONS.md).
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        cream: '#FBF6EC',
        sand: '#F3E9D6',
        warmwhite: '#FFFDF8',
        line: '#E6D9C0',
        honey: '#E0A42E',
        espresso: '#2B1D12',
        cocoa: '#6B5846',
        terracotta: { DEFAULT: '#B4531A', deep: '#98430F' },
        brick: '#A63A2B',
        // Functional status indicators only (paid, delivered, in stock). Never a brand color.
        'status-success': '#4F7A4A',
      },
    },
  },
  plugins: [],
} satisfies Config;
