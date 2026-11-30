import { Link } from '../lib/router';
import { StatePanel } from './StatePanel';

export function NotFound({ title = 'পাতাটি পাওয়া যায়নি', message = 'আপনি যে পাতাটি খুঁজছেন সেটি নেই বা সরানো হয়েছে।' }: { title?: string; message?: string }) {
  return (
    <section className="pdp">
      <StatePanel title={title} message={message}>
        <Link className="btn" to="/#products">
          সব পণ্য দেখুন
        </Link>
      </StatePanel>
    </section>
  );
}
