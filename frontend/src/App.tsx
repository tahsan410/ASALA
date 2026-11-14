// TEMPORARY page: confirms the approved palette is wired in. Not the storefront.
const palette = [
  { name: 'Cream', hex: '#FBF6EC', role: 'Page background' },
  { name: 'Sand', hex: '#F3E9D6', role: 'Alternate sections' },
  { name: 'Warm White', hex: '#FFFDF8', role: 'Cards, inputs' },
  { name: 'Line', hex: '#E6D9C0', role: 'Borders' },
  { name: 'Honey', hex: '#E0A42E', role: 'Highlights' },
  { name: 'Espresso', hex: '#2B1D12', role: 'Text, footer' },
  { name: 'Cocoa', hex: '#6B5846', role: 'Secondary text' },
  { name: 'Terracotta', hex: '#B4531A', role: 'Buttons, links' },
  { name: 'Terracotta Deep', hex: '#98430F', role: 'Hover' },
  { name: 'Brick', hex: '#A63A2B', role: 'Discount, errors' },
];

export default function App() {
  return (
    <main className="min-h-screen bg-cream text-espresso">
      <div className="mx-auto max-w-5xl px-4 py-8 sm:px-6">
        <div className="mb-6 inline-block rounded-lg border-2 border-dashed border-cocoa px-4 py-2 text-sm text-cocoa">
          ASALA logo (temporary placeholder)
        </div>
        <h1 className="text-3xl font-bold">Design system check</h1>
        <p className="mt-2 text-cocoa">
          Temporary page. It only confirms the approved palette is wired in.
        </p>
        <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-5">
          {palette.map((c) => (
            <div key={c.hex} className="rounded-xl border border-line bg-warmwhite p-3">
              <div className="h-16 rounded-lg border border-line" style={{ backgroundColor: c.hex }} />
              <p className="mt-2 text-sm font-semibold">{c.name}</p>
              <p className="font-mono text-xs">{c.hex}</p>
              <p className="text-xs text-cocoa">{c.role}</p>
            </div>
          ))}
        </div>
        <div className="mt-8 flex flex-wrap items-center gap-3">
          <button className="rounded-full bg-terracotta px-6 py-3 font-semibold text-white hover:bg-terracotta-deep">
            Primary button
          </button>
          <span className="rounded-full bg-brick px-3 py-1 text-xs font-semibold text-white">Discount badge</span>
          <span className="text-sm font-semibold text-status-success">In stock (status only)</span>
        </div>
      </div>
    </main>
  );
}
