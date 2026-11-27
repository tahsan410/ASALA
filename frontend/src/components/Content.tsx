import { useState, type FormEvent } from 'react';
import { useToast } from '../state/toast';

const features = [
  {
    title: 'মানসম্মত নির্বাচন',
    text: 'প্রতিটি পণ্যে যত্নশীল বাছাই',
    icon: (
      <>
        <path d="M24 5 39 11v12c0 10-7 16-15 20C16 39 9 33 9 23V11L24 5Z" />
        <path d="m17 24 5 5 10-11" />
      </>
    ),
  },
  {
    title: 'বিশুদ্ধতার প্রতি অঙ্গীকার',
    text: 'সততা ও স্বচ্ছতাকে অগ্রাধিকার',
    icon: <path d="M24 41S7 31 7 18a9 9 0 0 1 17-4 9 9 0 0 1 17 4c0 13-17 23-17 23Z" />,
  },
  {
    title: 'যত্নশীল প্যাকেজিং',
    text: 'নিরাপদে পৌঁছে দেওয়ার প্রয়াস',
    icon: (
      <>
        <path d="M6 16 24 6l18 10v22H6V16Z" />
        <path d="M6 16h36M18 38V24h12v14" />
      </>
    ),
  },
  {
    title: 'বিশ্বস্ত সেবা',
    text: 'আপনার সন্তুষ্টিই আমাদের অগ্রাধিকার',
    icon: (
      <>
        <path d="M7 25a17 17 0 1 1 5 12" />
        <path d="M7 12v13h13M24 15v10l7 4" />
      </>
    ),
  },
];

export function Features() {
  return (
    <section className="features">
      <div className="section-head">
        <div className="eyebrow">THE ASALA PROMISE</div>
        <h2>কেন ASALA?</h2>
      </div>
      <div className="feature-grid">
        {features.map((f) => (
          <div className="feature" key={f.title}>
            <div className="feature-icon">
              <svg viewBox="0 0 48 48" aria-hidden="true" focusable="false">
                {f.icon}
              </svg>
            </div>
            <h3>{f.title}</h3>
            <p>{f.text}</p>
          </div>
        ))}
      </div>
    </section>
  );
}

export function Story() {
  return (
    <section className="story">
      <div className="story-img">
        <img loading="lazy" decoding="async" src="/images/collection.webp" alt="ASALA পণ্যের সাজানো সংগ্রহ" />
      </div>
      <div className="story-copy">
        <div className="eyebrow">ROOTED IN NATURE</div>
        <h2>প্রতিটি পণ্যের পেছনে থাকুক একটি সুন্দর গল্প।</h2>
        <p>প্রকৃতি ও ঐতিহ্যের অনুপ্রেরণায়, প্রতিটি নির্বাচনে যত্ন আর প্রতিটি অভিজ্ঞতায় আস্থা।</p>
        <a href="#story">ASALA সম্পর্কে জানুন ↗</a>
      </div>
    </section>
  );
}

// SAMPLE opinions for the design demo only. Replace with real customer reviews before launch.
const quotes = [
  { text: 'চায়ের স্বাদ ও প্যাকেজিং—দুটোই বেশ ভালো লেগেছে। উপহার হিসেবেও দারুণ।', name: 'সামিয়া রহমান' },
  { text: 'অর্ডার করার অভিজ্ঞতা সহজ ছিল। পণ্যটি সুন্দরভাবে হাতে পেয়েছি।', name: 'নাফিস ইকবাল' },
  { text: 'মধুর প্যাকেজিং বেশ যত্নের। আবারও অর্ডার করার ইচ্ছা আছে।', name: 'তাসনিম আহমেদ' },
];

export function Testimonials() {
  return (
    <section className="section">
      <div className="section-head">
        <div className="eyebrow">KIND WORDS</div>
        <h2>আমাদের ক্রেতাদের অভিজ্ঞতা</h2>
      </div>
      <div className="testimonials">
        {quotes.map((q) => (
          <figure className="quote" key={q.name}>
            <div className="stars" aria-label="৫ তারা">
              ★★★★★
            </div>
            <blockquote>
              <p>“{q.text}”</p>
            </blockquote>
            <figcaption>— {q.name}</figcaption>
          </figure>
        ))}
      </div>
      <div className="demo-note">* এগুলো ওয়েবসাইট ডেমোর জন্য তৈরি নমুনা মতামত।</div>
    </section>
  );
}

export function Newsletter() {
  const { show } = useToast();
  const [email, setEmail] = useState('');

  const submit = (e: FormEvent) => {
    e.preventDefault();
    show('ধন্যবাদ! এটি একটি ডেমো সাবস্ক্রিপশন।');
    setEmail('');
  };

  return (
    <section className="newsletter">
      <div className="eyebrow">A NOTE FROM ASALA</div>
      <h2>ASALA-এর সঙ্গে যুক্ত থাকুন</h2>
      <p>নতুন সংগ্রহ, বিশেষ আয়োজন এবং আমাদের গল্প জানতে সাবস্ক্রাইব করুন।</p>
      <form className="subscribe" onSubmit={submit}>
        <input
          type="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="আপনার ইমেইল ঠিকানা"
          aria-label="ইমেইল ঠিকানা"
        />
        <button type="submit">সাবস্ক্রাইব</button>
      </form>
    </section>
  );
}
