from poster_pipeline import (
    configure_logging,
    create_database,
    main,
    process_folder,
    process_poster,
    search_posters,
    sync_archive,
    verify_database,
)


__all__ = [
    "configure_logging",
    "create_database",
    "process_folder",
    "process_poster",
    "search_posters",
    "sync_archive",
    "verify_database",
]


if __name__ == "__main__":
    main()
