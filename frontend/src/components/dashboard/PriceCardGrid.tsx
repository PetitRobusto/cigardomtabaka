import { motion, AnimatePresence } from 'framer-motion';
import { PriceCard } from './PriceCard';
import type { CigarListItem } from '../../types';

interface PriceCardGridProps {
  cigars: CigarListItem[];
  singleSource?: boolean;
  onCardClick: (cigar: CigarListItem) => void;
}

export function PriceCardGrid({ cigars, singleSource, onCardClick }: PriceCardGridProps) {
  return (
    <motion.div
      data-guide="prices-list"
      className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5 gap-4"
      layout
    >
      <AnimatePresence mode="popLayout">
        {cigars.map((cigar, i) => (
          <PriceCard
            key={cigar.cigar_id}
            cigar={cigar}
            singleSource={singleSource}
            index={i}
            onClick={() => onCardClick(cigar)}
          />
        ))}
      </AnimatePresence>
    </motion.div>
  );
}
