# Interview preparation

## Questions to expect

- **Why two encoders?** Contrastive language-image alignment can retrieve by description. DINOv2 provides complementary appearance features. Their coordinates have different meaning, so search each space independently and combine scores and metadata features after retrieval.
- **How does FAISS compression affect recall?** HNSW kept the full float vectors and achieved high recall. IVF-PQ compressed a million-vector index substantially but discarded information needed to order tightly clustered neighbors. Exact scoring of a larger compressed shortlist recovered recall at an additional float-store and latency cost. Quote the measured workload and hardware.
- **What makes a split valid?** Train, validation, and test share zero physical identities. A test query can match a different view of its held-out identity in the test gallery. Keep visually similar objects independently labeled and include identities absent from the gallery.
- **Why is similarity not confidence?** Similarity measures a geometric relationship. Confidence learns the empirical correctness of the top candidate across both present and absent queries. Report reliability and coverage alongside a threshold, then require human evidence review in every case.
- **How does the event system recover?** PostgreSQL commits the outbox entry with state. Redis carries the ID, while a transactional worker lock and finished marker guarantee repeatable processing. A crashed consumer's pending entries are reclaimed after the idle window.
- **Why is the vector clock serialized?** Sequence numbers alone can reserve IDs in a different order from transaction commit. The clock row makes committed journal revisions a safe replay boundary. Analyze it before scaling parallel workers.
- **What remains to test in a pilot?** Measure matching for nearly identical transit belongings with local images and independent ground truth. Report Kannada, mixed queries, route uncertainty, false releases, station workflow, and calibration by category. The benchmark's vector workload and controlled photos answer narrower questions.
