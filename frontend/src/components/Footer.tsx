import { navLinks, site } from '../data/site';

export function Footer() {
  const c = site.contact;
  return (
    <footer className="footer" id="contact">
      <div className="footer-grid">
        <div>
          {/* The approved original logo, shown with its own background and not recoloured. */}
          <a className="footer-logo" href="#home" aria-label="ASALA — হোম">
            <img src="/brand/asala-logo.webp" width="150" height="150" loading="lazy" alt="ASALA — Authenticity is our origin" />
          </a>
          <p>প্রকৃতি, ঐতিহ্য ও বিশুদ্ধতার প্রতি সম্মান রেখে যত্নে বেছে নেওয়া প্রতিটি পণ্য।</p>
        </div>
        <div>
          <h4>দ্রুত লিংক</h4>
          {navLinks.slice(0, 4).map((l) => (
            <a key={l.href} href={l.href}>
              {l.label}
            </a>
          ))}
        </div>
        <div>
          <h4>সহায়তা</h4>
          <a href="#contact">যোগাযোগ</a>
          <a href="#contact">ডেলিভারি তথ্য</a>
          <a href="#contact">রিটার্ন নীতিমালা</a>
          <a href="#contact">সাধারণ জিজ্ঞাসা</a>
        </div>
        <div>
          <h4>যোগাযোগ</h4>
          <a href={c.phoneHref}>{c.phoneDisplay}</a>
          <a href={`mailto:${c.email}`}>{c.email}</a>
          <p>{c.city}</p>
          <a href="#contact">Facebook &nbsp; Instagram</a>
        </div>
      </div>
      <div className="copyright">© 2026 ASALA. All rights reserved. &nbsp; AUTHENTICITY IS OUR ORIGIN.</div>
    </footer>
  );
}
