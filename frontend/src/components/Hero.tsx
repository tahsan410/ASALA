export function Hero() {
  return (
    <section className="hero">
      <div className="hero-copy">
        <div className="eyebrow">AUTHENTICITY IS OUR ORIGIN</div>
        <h1>
          <span className="hero-title-main">প্রকৃতির বিশুদ্ধতা,</span>
          <br />
          <span className="hero-title-accent">ঐতিহ্যের ছোঁয়ায়।</span>
        </h1>
        <p>
          প্রতিটি পণ্যে যত্ন, প্রতিটি নির্বাচনে সততা। ASALA নিয়ে এসেছে আপনার প্রতিদিনের জীবনে খাঁটি স্বাদ ও আস্থার এক নতুন অভিজ্ঞতা।
        </p>
        <div className="btns">
          <a className="btn" href="#products">
            আমাদের পণ্য দেখুন
          </a>
          <a className="btn btn-outline" href="#story">
            আমাদের গল্প জানুন
          </a>
        </div>
      </div>
      <div className="hero-visual">
        <img src="/images/collection.webp" alt="চা, মধু, ঘি, মসলা ও বাদামের ASALA সংগ্রহ" />
        <div className="hero-tag">A THOUGHTFUL SELECTION · ASALA</div>
      </div>
    </section>
  );
}

export function Intro() {
  return (
    <section className="intro" id="story">
      <div className="intro-img">
        <img loading="lazy" decoding="async" src="/images/tea-set.webp" alt="ASALA চায়ের টিন, পাউচ ও কাঠের চামচ" />
      </div>
      <div className="intro-copy">
        <div className="eyebrow">OUR PHILOSOPHY</div>
        <h2>
          শিকড়ের কাছে,
          <br />
          বিশুদ্ধতার পথে।
        </h2>
        <p>
          ASALA বিশ্বাস করে, ভালো পণ্যের শুরু হয় সঠিক নির্বাচন থেকে। প্রকৃতি, ঐতিহ্য এবং বিশুদ্ধতার প্রতি সম্মান রেখেই আমরা বেছে নিই প্রতিটি পণ্য। আমাদের কাছে মান শুধু একটি প্রতিশ্রুতি নয়, এটি আমাদের পরিচয়।
        </p>
        <a className="text-link" href="#contact">
          আমাদের সম্পর্কে আরও জানুন ↗
        </a>
      </div>
    </section>
  );
}
