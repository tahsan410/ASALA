// Site-wide text and contact details. Placeholders are marked TODO and must be replaced before launch.
export const site = {
  name: 'ASALA',
  tagline: 'AUTHENTICITY IS OUR ORIGIN',
  announcement: 'ASALA-তে আপনাকে স্বাগতম  |  বিশুদ্ধতা ও আভিজাত্যের এক নতুন অভিজ্ঞতা',
  contact: {
    // TODO(owner): real phone, email, city and social links.
    phoneDisplay: '+880 1XXXXXXXXX',
    phoneHref: 'tel:+8801XXXXXXXXX',
    email: 'hello@asala.example',
    city: 'ঢাকা, বাংলাদেশ',
  },
} as const;

export const navLinks = [
  { href: '#home', label: 'হোম' },
  { href: '#story', label: 'আমাদের গল্প' },
  { href: '#products', label: 'সকল পণ্য' },
  { href: '#categories', label: 'আমাদের সংগ্রহ' },
  { href: '/track-order', label: 'অর্ডার ট্র্যাকিং' },
  { href: '#contact', label: 'যোগাযোগ' },
] as const;
