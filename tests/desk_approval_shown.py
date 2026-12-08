"""What a page showing this version would send to an approve route."""
from mc import desk, desk_pieces, desk_release_stamp


def shown(piece_id, version_id):
    piece = desk._read_store()['pieces'][piece_id]
    version = desk_pieces._find_version(piece, version_id)
    return desk_release_stamp.digest(desk_release_stamp.shown_parts(piece, version, fresh=True))
