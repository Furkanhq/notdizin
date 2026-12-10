---
title: Stacks, Queues and Hash Tables
keywords: stack, queue, hash table
---

# Stacks, Queues and Hash Tables

CENG 213, weeks 3 to 5. The guest lecturer teaches in English, so these notes are in English too. The quiz asked for hand-traced examples, not definitions.

## Stack

A stack is a last in, first out (LIFO) structure. Only the top element is reachable, like a pile of plates.

- `push(x)` puts x on top
- `pop()` removes the top element and returns it
- `peek()` returns the top element without removing it

All three run in O(1). An array with a `top` index or a singly linked list both work. Popping from an empty stack is called underflow.

Typical uses: the function call stack, undo history, depth-first search, and evaluating postfix expressions. For `3 4 + 2 *` push 3 and 4, replace them with 7, push 2, replace both with 14.

### Checking balanced brackets

Scan the text from left to right. Push every opening bracket. For every closing bracket, pop one element and compare. The text is balanced if every comparison succeeds and the stack is empty at the end.

```python
PAIRS = {")": "(", "]": "[", "}": "{"}


def is_balanced(text):
    stack = []
    for char in text:
        if char in PAIRS.values():
            stack.append(char)
        elif char in PAIRS and (not stack or stack.pop() != PAIRS[char]):
            return False
    return not stack
```

`([])` passes. `([)]` fails even though the counts are equal, so counting brackets is not enough.

## Queue

A queue is first in, first out (FIFO): `enqueue` adds at the rear, `dequeue` removes from the front. Examples are printer jobs, breadth-first search and the ready queue of an operating system. A deque allows both operations at both ends.

### Circular buffer

With a plain array, every dequeue leaves an unused cell at the front. A circular buffer reuses those cells by wrapping the index around:

```text
rear = (rear + 1) % capacity
```

Watch out: `front == rear` is true both when the buffer is full and when it is empty. Either keep a separate size counter or always leave one cell unused.

## Hash table

A hash table stores key-value pairs in an array of m buckets. A hash function turns the key into a bucket index, for integers often h(k) = k mod m with m prime. A good hash function is deterministic, cheap to compute, and spreads the keys evenly.

The load factor is the number of stored keys divided by the number of buckets, α = n / m. As long as it stays bounded, search, insertion and deletion take O(1) time on average. The worst case is O(n), when all keys end up in the same bucket. The keys are not stored in sorted order, so range queries need a search tree instead.

### Collision resolution

A collision happens when two different keys get the same index. It is unavoidable in practice: with 365 buckets and only 23 random keys the probability of at least one collision is already above 50% (the birthday paradox).

**Separate chaining** keeps a linked list in every bucket. It is easy to implement, deletion is simple, and the load factor may exceed 1.

**Open addressing** stores everything in the array itself and probes other cells until it finds a free one:

- Linear probing tries h, h + 1, h + 2 and so on. It is cache friendly, but occupied cells form long runs (primary clustering).
- Quadratic probing tries h + 1, h + 4, h + 9, which breaks up the runs.
- Double hashing takes the step size from a second hash function.

Deleting under open addressing is tricky. If the cell were simply emptied, later searches would stop too early, so the cell is marked with a tombstone.

Worked example with m = 11, h(k) = k mod 11 and linear probing:

| Key | h(k) | Cells tried | Stored in |
|---|---|---|---|
| 27 | 5 | 5 | 5 |
| 18 | 7 | 7 | 7 |
| 29 | 7 | 7, 8 | 8 |
| 28 | 6 | 6 | 6 |
| 39 | 6 | 6, 7, 8, 9 | 9 |
| 13 | 2 | 2 | 2 |
| 16 | 5 | 5, 6, 7, 8, 9, 10 | 10 |

The last key needs six probes although only six of the eleven cells were occupied. That is clustering in action.

### Rehashing

When the load factor passes a threshold (around 0.7 for open addressing), allocate an array about twice as large and insert every key again. Copying the cells is not enough, because every index depends on m. One rehash costs O(n), but it happens so rarely that the amortized cost of an insertion is still O(1). Dynamic arrays such as Python lists rely on the same argument.

## Which structure when

| Need | Structure | Cost |
|---|---|---|
| Most recent item first | stack | O(1) |
| Order of arrival | queue | O(1) |
| Lookup by key | hash table | O(1) on average |
| Sorted order or ranges | balanced search tree | O(log n) |
| Always the smallest item | heap | O(log n) |

## Practice questions

1. Implement a queue with two stacks. What is the amortized cost of `dequeue`?
2. Insert 16, 38, 9, 71, 20 into a table of size 11 with separate chaining.
3. Why must Python dictionary keys be immutable?
