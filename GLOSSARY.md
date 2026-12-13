# Glossary

- **Snapshot**: One immutable ticket PNG for one draft revision, with its order number and calibration version.
- **Print confirm**: The one explicit approval that queues the first job for a snapshot.
- **Reprint**: An explicit request for another job for the same snapshot. It also covers a retry after a failed job.
- **Job**: One request to print one snapshot once. States: queued, sending, sent, failed, uncertain, canceled.
- **Attempt**: One connection try inside a job.
- **Sent**: All bytes reached the printer socket. It does not prove that paper came out.
- **Uncertain**: Some bytes may have reached the printer. Paper may exist.
- **Transmitted snapshot**: A snapshot with at least one sent or uncertain job.
