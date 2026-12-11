BASE_DATA_SYNC_ALLOWED_FIELDS = [
    "auto_add_new_properties",
    "delete_unmatched_rows",
    "two_way_sync",
]

DATA_SYNC_JOB_STATE_FETCHING_ROWS = "data-sync-fetching-rows"
DATA_SYNC_JOB_STATE_WRITING_ROWS = "data-sync-writing-rows"
DATA_SYNC_JOB_STATE_DELETING_ROWS = "data-sync-deleting-rows"

DATA_SYNC_ROWS_BATCH_SIZE = 2000
"""How many rows a sync fetches, compares and writes at a time."""
