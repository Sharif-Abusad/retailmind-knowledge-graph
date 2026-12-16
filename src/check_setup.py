"""
check_setup.py - Step 0 sanity check.

Run:   .venv\\Scripts\\python.exe src\\check_setup.py

It tests the two connections the project needs:
  1. Can we reach the Neo4j Aura database?
  2. Can we reach the LLM on Groq?
"""

from config import LLM_MODEL, get_llm_client, get_neo4j_driver


def check_neo4j():
    print("1) Checking Neo4j Aura connection...")
    try:
        driver = get_neo4j_driver()
        driver.verify_connectivity()          # opens the line and says "hello"
        # Run the simplest possible Cypher query to prove queries work.
        records, _, _ = driver.execute_query("RETURN 'Hello from Neo4j!' AS msg")
        print("   OK ->", records[0]["msg"])
        driver.close()
        return True
    except Exception as e:
        print("   FAILED ->", e)
        return False


def check_llm():
    print(f"2) Checking Groq connection (model: {LLM_MODEL})...")
    try:
        client = get_llm_client()

        # a) Listing models proves the key works and shows what's available.
        available = sorted(m.id for m in client.models.list().data)
        if LLM_MODEL not in available:
            print(f"   FAILED -> '{LLM_MODEL}' not available. Options:")
            for name in available:
                print("      -", name)
            return False

        # b) One tiny chat request proves the model actually answers.
        reply = client.chat.completions.create(
            model=LLM_MODEL,
            messages=[{"role": "user", "content": "Reply with exactly: Hello from the LLM!"}],
        )
        print("   OK ->", reply.choices[0].message.content.strip())
        return True
    except Exception as e:
        print("   FAILED ->", e)
        return False


if __name__ == "__main__":
    neo_ok = check_neo4j()
    llm_ok = check_llm()
    print()
    if neo_ok and llm_ok:
        print("All good! Setup is complete - ready for Step 1.")
    else:
        print("Fix the FAILED item(s) above, then run this script again.")
