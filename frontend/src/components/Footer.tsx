import { navLinks, site } from '../data/site';
import { Link } from '../lib/router';

export function Footer() {
  const c = site.contact;
  return (
    <footer className="footer" id="contact">
      <div className="footer-grid">
        <div>
          {/* The approved original logo, shown with its own background and not recoloured. */}
          <Link className="footer-logo" to="#home" aria-label="ASALA — হোম">
            <img src="/brand/asala-logo.webp" width="150" height="150" loading="lazy" alt="ASALA — Authenticity is our origin" />
          </Link>
          <p>প্রকৃতি, ঐতিহ্য ও বিশুদ্ধতার প্রতি সম্মান রেখে যত্নে বেছে নেওয়া প্রতিটি পণ্য।</p>
        </div>
        <div>
          <h4>দ্রুত লিংক</h4>
          {navLinks.slice(0, 4).map((l) => (
            <Link key={l.href} to={l.href}>
              {l.label}
            </Link>
          ))}
        </div>
        <div>
          <h4>সহায়তা</h4>
          <Link to="#contact">যোগাযোগ</Link>
          <Link to="#contact">ডেলিভারি তথ্য</Link>
          <Link to="#contact">রিটার্ন নীতিমালা</Link>
          <Link to="#contact">সাধারণ জিজ্ঞাসা</Link>
        </div>
        <div>
          <h4>যোগাযোগ</h4>
          <a href={c.phoneHref}>{c.phoneDisplay}</a>
          <a href={`mailto:${c.email}`}>{c.email}</a>
          <p>{c.city}</p>
          <Link to="#contact">Facebook &nbsp; Instagram</Link>
        </div>
      </div>
      <div className="copyright">© 2026 ASALA. All rights reserved. &nbsp; AUTHENTICITY IS OUR ORIGIN.</div>
    </footer>
  );
}
