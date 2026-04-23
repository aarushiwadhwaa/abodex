"""
messaging.py
------------
The chat / messaging part of AbodeX.

Students can send messages to landlords from inside the app. The
actual database reads and writes live in data.py — this file focuses on:
  1. A couple of small wrapper functions (send, get thread, list inbox)
  2. The chat UI rendered with Streamlit's built-in chat widgets
"""

import streamlit as st

from data import (
    fetch_messages,
    fetch_user_conversations,
    insert_message,
)


# ===============================================================
# Thin wrappers around the database helpers in data.py
# (We keep the UI code separate from SQL code.)
# ===============================================================

def send_message(listing_id, sender, receiver, message):
    """Save one chat message. Ignores empty / whitespace-only text."""
    # Don't spam the database with blank submissions.
    if message is None or message.strip() == "":
        return
    insert_message(listing_id, sender, receiver, message.strip())


def get_thread(listing_id, user_email):
    """Return every message in this listing's conversation, oldest first."""
    return fetch_messages(listing_id, user_email)


def list_conversations(user_email):
    """Return a summary of every conversation the user has, newest first."""
    return fetch_user_conversations(user_email)


# ===============================================================
# Chat UI — drawn with Streamlit's built-in chat components
# ===============================================================

def render_chat(listing, user_email, key_prefix="chat"):
    """Draw the chat panel for ONE listing.

    The panel has three parts:
      1. A header showing the listing title and the landlord.
      2. The list of past messages, as chat bubbles.
      3. A text box + Send button at the bottom.
    """
    listing_id = listing["id"]
    landlord_id = listing.get("contact_id") or ("landlord_" + str(listing_id))

    # --- Header ---
    st.subheader("Chat with " + str(landlord_id))
    st.caption(
        "About: **" + str(listing.get("title", "")) + "**"
        " — " + str(listing.get("city", ""))
    )

    # --- Message history ---
    thread = get_thread(listing_id, user_email)
    if len(thread) == 0:
        st.info("No messages yet. Say hi to the landlord to get started!")
    else:
        # Show each message as a chat bubble. Streamlit's `st.chat_message`
        # uses "user" (right-aligned) and "assistant" (left-aligned) roles.
        for msg in thread:
            if msg["sender"] == user_email:
                role = "user"       # our student -> right side
            else:
                role = "assistant"  # landlord -> left side
            with st.chat_message(role):
                st.write(msg["message"])
                st.caption(msg["timestamp"])

    # --- Input box + Send button ---
    # Wrapping the input in a form lets the user hit Enter to send.
    form_key = key_prefix + "_form_" + str(listing_id)
    with st.form(key=form_key, clear_on_submit=True):
        text = st.text_input("Your message")
        submitted = st.form_submit_button("Send")

        if submitted and text.strip() != "":
            # 1. Save the student's message.
            send_message(listing_id, user_email, landlord_id, text)

            # 2. For the demo only: auto-reply from the landlord the very
            #    first time the student writes. In a real app this would
            #    come from the landlord asynchronously.
            existing = get_thread(listing_id, user_email)
            if len(existing) == 1:
                auto_reply = (
                    "Hi! Thanks for reaching out — the room is still "
                    "available. Let me know what dates you're planning "
                    "and we can arrange a viewing."
                )
                send_message(listing_id, landlord_id, user_email, auto_reply)

            # 3. Re-run the script so the new message appears immediately.
            st.rerun()


def render_inbox(user_email, listings_by_id):
    """Draw the Messages tab: list of conversations + the open chat.

    `listings_by_id` is a dict of {listing_id: full listing dict} so we
    can hand the selected conversation off to render_chat.
    """
    conversations = list_conversations(user_email)

    # Empty state — no messages yet.
    if len(conversations) == 0:
        st.info(
            "You don't have any conversations yet. "
            "Open a listing and click **Message landlord** to start one."
        )
        return

    # Two-column layout: left = inbox list, right = open chat.
    col_left, col_right = st.columns([1, 2], gap="large")

    with col_left:
        st.markdown("#### Inbox")

        # Remember which conversation the user last clicked on.
        if "open_thread_id" not in st.session_state:
            st.session_state.open_thread_id = conversations[0]["listing_id"]

        # Draw one button per conversation.
        for conv in conversations:
            title = conv.get("title") or "Listing"
            city = conv.get("city") or ""
            last_msg = conv.get("last_message") or ""
            preview = last_msg[:60]  # first 60 chars only
            label = "**" + title + "** — " + city + "\n\n_" + preview + "_"

            btn_key = "open_" + str(conv["listing_id"])
            if st.button(label, key=btn_key, use_container_width=True):
                st.session_state.open_thread_id = conv["listing_id"]

    with col_right:
        # Look up the full listing for the currently-open thread.
        listing_id = st.session_state.open_thread_id
        listing = listings_by_id.get(listing_id)

        # If the listing isn't in the current search results (e.g. the
        # user searched a different city), build a stub so the chat UI
        # still renders properly.
        if listing is None:
            listing = {
                "id": listing_id,
                "title": "Listing",
                "city": "",
                "contact_id": "landlord_" + str(listing_id),
            }

        render_chat(listing, user_email, key_prefix="inbox")
